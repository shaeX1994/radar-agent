"""Structured execution tracing, secret redaction, and Token/Cost ledger."""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field


def redact_secrets(text: str, secrets: list[str] | None = None) -> str:
    """Mask API keys and bearer tokens before writing to logs or trace files."""
    out = re.sub(r"([?&]key=)[^&\s\"']+", r"\1***", str(text))
    out = re.sub(r"(Bearer\s+)[^\s\"']+", r"\1***", out, flags=re.IGNORECASE)
    if secrets:
        for secret in secrets:
            if secret and len(secret) >= 6:
                out = out.replace(secret, "***")
    return out


class TraceEvent(BaseModel):
    ts: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    trace_id: str
    thread_id: str
    node: str
    event_type: Literal["llm_call", "node_end", "guardrail", "hitl", "error"] = "node_end"
    provider: str = ""
    model: str = ""
    tier: str = ""
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    status: Literal["ok", "retry", "no_go", "blocked", "error"] = "ok"
    retry_attempt: int = 0
    detail: dict[str, Any] = Field(default_factory=dict)


class TraceSummary(BaseModel):
    trace_id: str
    thread_id: str
    total_events: int
    llm_calls: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_cost_usd: float
    total_latency_ms: float
    by_node_ms: dict[str, float]
    by_tier_cost_usd: dict[str, float]
    error_count: int


class TraceLedger:
    """Append-only JSONL tracer with in-memory cost/latency aggregation."""

    def __init__(
        self,
        thread_id: str,
        run_dir: Path,
        trace_id: str | None = None,
        secrets: list[str] | None = None,
    ) -> None:
        self.thread_id = thread_id
        self.trace_id = trace_id or f"tr_{uuid.uuid4().hex[:10]}"
        self.run_dir = run_dir
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.trace_path = self.run_dir / "trace.jsonl"
        self._secrets = secrets or []
        self.events: list[TraceEvent] = []

    def record(self, event: TraceEvent) -> TraceEvent:
        safe_json = redact_secrets(event.model_dump_json(), self._secrets)
        safe_event = TraceEvent.model_validate_json(safe_json)
        self.events.append(safe_event)
        with self.trace_path.open("a", encoding="utf-8") as fh:
            fh.write(safe_event.model_dump_json() + "\n")
        return safe_event

    def summarize(self) -> TraceSummary:
        return summarize_trace_events(
            self.events,
            trace_id=self.trace_id,
            thread_id=self.thread_id,
        )


def load_trace_file(path: Path) -> list[TraceEvent]:
    events: list[TraceEvent] = []
    if not path.is_file():
        return events
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        events.append(TraceEvent.model_validate(json.loads(stripped)))
    return events


def summarize_trace_events(
    events: list[TraceEvent],
    trace_id: str = "",
    thread_id: str = "",
) -> TraceSummary:
    if events:
        trace_id = trace_id or events[0].trace_id
        thread_id = thread_id or events[0].thread_id

    by_node_ms: dict[str, float] = {}
    by_tier_cost: dict[str, float] = {}
    llm_calls = 0
    prompt_tokens = 0
    completion_tokens = 0
    total_cost = 0.0
    total_latency = 0.0
    errors = 0

    for ev in events:
        if ev.event_type == "llm_call":
            llm_calls += 1
        prompt_tokens += ev.prompt_tokens
        completion_tokens += ev.completion_tokens
        total_cost += ev.cost_usd
        total_latency += ev.latency_ms
        by_node_ms[ev.node] = round(by_node_ms.get(ev.node, 0.0) + ev.latency_ms, 2)
        if ev.tier:
            by_tier_cost[ev.tier] = round(by_tier_cost.get(ev.tier, 0.0) + ev.cost_usd, 6)
        if ev.status == "error":
            errors += 1

    return TraceSummary(
        trace_id=trace_id,
        thread_id=thread_id,
        total_events=len(events),
        llm_calls=llm_calls,
        total_prompt_tokens=prompt_tokens,
        total_completion_tokens=completion_tokens,
        total_cost_usd=round(total_cost, 6),
        total_latency_ms=round(total_latency, 2),
        by_node_ms=by_node_ms,
        by_tier_cost_usd=by_tier_cost,
        error_count=errors,
    )
