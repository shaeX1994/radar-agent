"""Pure-Python async LLM client with model routing, retry/backoff, redaction, and mock mode."""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Callable
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from radar_agent.config import ModelsRegistry, RadarSettings
from radar_agent.core.tracer import TraceEvent, TraceLedger, redact_secrets

_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class LLMResponse(BaseModel):
    content: str
    provider: str
    model: str
    tier: Literal["fast", "strong"]
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float = 0.0


class LLMClientError(RuntimeError):
    """Raised when an LLM call fails after retries."""


MockResponder = Callable[[str, str, str], str]


class AsyncLLMClient:
    """Framework-agnostic async LLM client supporting DeepSeek, Gemini, and deterministic Mock."""

    def __init__(
        self,
        settings: RadarSettings,
        tracer: TraceLedger | None = None,
        mock_responder: MockResponder | None = None,
    ) -> None:
        self.settings = settings
        self.registry: ModelsRegistry = settings.load_models_registry()
        self.tracer = tracer
        self._mock_responder = mock_responder
        self._secrets = settings.secrets_list()

    def resolve_route(self, tier: Literal["fast", "strong"]) -> tuple[str, str]:
        if self.settings.mock_mode:
            return "mock", f"mock-{tier}"
        if tier == "fast":
            return self.settings.fast_provider, self.settings.fast_model
        return self.settings.strong_provider, self.settings.strong_model

    async def complete(
        self,
        prompt: str,
        *,
        node: str,
        tier: Literal["fast", "strong"] = "strong",
        system_prompt: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        retry_attempt: int = 0,
    ) -> LLMResponse:
        provider, model = self.resolve_route(tier)
        t0 = time.perf_counter()

        try:
            if provider == "mock":
                content, p_tok, c_tok = self._run_mock(node, prompt, model)
            elif provider == "deepseek":
                content, p_tok, c_tok = await self._call_deepseek(
                    model=model,
                    prompt=prompt,
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            elif provider == "gemini":
                content, p_tok, c_tok = await self._call_gemini(
                    model=model,
                    prompt=prompt,
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            else:
                raise LLMClientError(f"Unsupported LLM provider: {provider}")
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            safe_err = redact_secrets(str(exc), self._secrets)
            if self.tracer is not None:
                self.tracer.record(
                    TraceEvent(
                        trace_id=self.tracer.trace_id,
                        thread_id=self.tracer.thread_id,
                        node=node,
                        event_type="error",
                        provider=provider,
                        model=model,
                        tier=tier,
                        latency_ms=elapsed_ms,
                        status="error",
                        retry_attempt=retry_attempt,
                        detail={"error": safe_err},
                    )
                )
            raise LLMClientError(safe_err) from exc

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        cost_usd = self.registry.estimate_cost_usd(model, p_tok, c_tok)
        resp = LLMResponse(
            content=content,
            provider=provider,
            model=model,
            tier=tier,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            latency_ms=elapsed_ms,
            cost_usd=cost_usd,
        )
        if self.tracer is not None:
            self.tracer.record(
                TraceEvent(
                    trace_id=self.tracer.trace_id,
                    thread_id=self.tracer.thread_id,
                    node=node,
                    event_type="llm_call",
                    provider=provider,
                    model=model,
                    tier=tier,
                    latency_ms=elapsed_ms,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    cost_usd=cost_usd,
                    status="ok",
                    retry_attempt=retry_attempt,
                )
            )
        return resp

    def _run_mock(self, node: str, prompt: str, model: str) -> tuple[str, int, int]:
        if self._mock_responder is not None:
            content = self._mock_responder(node, prompt, model)
        else:
            content = f"[mock:{node}] deterministic response"
        prompt_tokens = max(64, len(prompt) // 3)
        completion_tokens = max(32, len(content) // 3)
        return content, prompt_tokens, completion_tokens

    async def _post_with_retry(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> dict[str, Any]:
        last_err: Exception | None = None
        async with httpx.AsyncClient(timeout=self.settings.request_timeout_s) as client:
            for attempt in range(self.settings.http_max_retries):
                try:
                    resp = await client.post(url, json=payload, headers=headers)
                    if resp.status_code in _RETRYABLE_STATUS and attempt < self.settings.http_max_retries - 1:
                        delay = min(16.0, (2.0**attempt) + random.uniform(0.1, 0.5))
                        await asyncio.sleep(delay)
                        continue
                    resp.raise_for_status()
                    return resp.json()
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_err = exc
                    if attempt < self.settings.http_max_retries - 1:
                        delay = min(16.0, (2.0**attempt) + random.uniform(0.1, 0.5))
                        await asyncio.sleep(delay)
                        continue
                    raise
                except httpx.HTTPStatusError as exc:
                    body = redact_secrets(exc.response.text[:600], self._secrets)
                    raise LLMClientError(
                        f"HTTP {exc.response.status_code} from {redact_secrets(url, self._secrets)}: {body}"
                    ) from exc
        raise LLMClientError(f"Request failed after retries: {last_err}")

    async def _call_deepseek(
        self,
        *,
        model: str,
        prompt: str,
        system_prompt: str | None,
        temperature: float,
        max_tokens: int,
    ) -> tuple[str, int, int]:
        if not self.settings.deepseek_api_key:
            raise LLMClientError("DEEPSEEK_API_KEY is not configured")
        url = f"{self.settings.deepseek_base_url.rstrip('/')}/chat/completions"
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        data = await self._post_with_retry(
            url=url,
            payload={
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            },
            headers={
                "Authorization": f"Bearer {self.settings.deepseek_api_key}",
                "Content-Type": "application/json",
            },
        )
        content = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        return (
            content,
            int(usage.get("prompt_tokens", 0)),
            int(usage.get("completion_tokens", 0)),
        )

    async def _call_gemini(
        self,
        *,
        model: str,
        prompt: str,
        system_prompt: str | None,
        temperature: float,
        max_tokens: int,
    ) -> tuple[str, int, int]:
        if not self.settings.gemini_api_key:
            raise LLMClientError("GEMINI_API_KEY is not configured")
        url = f"{_GEMINI_BASE}/models/{model}:generateContent?key={self.settings.gemini_api_key}"
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        data = await self._post_with_retry(
            url=url,
            payload=payload,
            headers={"Content-Type": "application/json"},
        )
        parts = data["candidates"][0]["content"]["parts"]
        content = "".join(p.get("text", "") for p in parts)
        usage = data.get("usageMetadata", {})
        return (
            content,
            int(usage.get("promptTokenCount", 0)),
            int(usage.get("candidatesTokenCount", 0)),
        )
