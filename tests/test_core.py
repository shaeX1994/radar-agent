"""Unit tests for core pure-Python primitives: JSON/FrontMatter parsing, Tracer, LLM routing, Skills."""

from __future__ import annotations

from pathlib import Path

import pytest

from radar_agent.config import RadarSettings
from radar_agent.core.json_utils import parse_frontmatter_markdown, parse_json_loose
from radar_agent.core.llm import AsyncLLMClient
from radar_agent.core.skills import SkillLoader
from radar_agent.core.tracer import TraceEvent, TraceLedger, load_trace_file, redact_secrets


def test_parse_json_loose_handles_fences_prose_and_raw_newlines() -> None:
    raw = '以下是输出：\n```json\n{"summary": "一段摘要", "article": "# 标题\n第一段\n\n第二段",}\n```\n请查收。'
    parsed = parse_json_loose(raw)
    assert parsed["summary"] == "一段摘要"
    assert "第一段" in parsed["article"]
    assert "第二段" in parsed["article"]


def test_parse_frontmatter_markdown_handles_quotes_without_json_escaping() -> None:
    raw = """---
summary: 采用 YAML front matter 输出，彻底规避长文双引号与换行导致的 JSON 解析崩溃。
---

# 架构复盘

正文里随意使用英文双引号 "shadow traffic" 和多段换行。
"""
    meta, body = parse_frontmatter_markdown(raw)
    assert "YAML front matter" in meta["summary"]
    assert '"shadow traffic"' in body


def test_redact_secrets_masks_keys_and_bearer_tokens() -> None:
    text = "POST https://api.example.com?key=AIzaSecret123456 Authorization: Bearer sk-live-999999"
    masked = redact_secrets(text, ["AIzaSecret123456", "sk-live-999999"])
    assert "AIzaSecret123456" not in masked
    assert "sk-live-999999" not in masked
    assert "***" in masked


@pytest.mark.asyncio
async def test_async_llm_client_mock_records_trace_and_cost(tmp_path: Path) -> None:
    settings = RadarSettings(mock_mode=True, runs_dir=tmp_path)
    ledger = TraceLedger(thread_id="t-01", run_dir=tmp_path / "t-01")
    client = AsyncLLMClient(settings=settings, tracer=ledger)

    r1 = await client.complete("screen prompt", node="topic_node", tier="fast")
    r2 = await client.complete("write prompt", node="write_node", tier="strong")

    assert r1.model == "mock-fast"
    assert r2.model == "mock-strong"
    assert r2.cost_usd > r1.cost_usd

    events = load_trace_file(ledger.trace_path)
    assert len(events) == 2
    summary = ledger.summarize()
    assert summary.llm_calls == 2
    assert summary.total_cost_usd > 0
    assert set(summary.by_tier_cost_usd.keys()) == {"fast", "strong"}


def test_skill_loader_finds_migrated_skills() -> None:
    settings = RadarSettings()
    loader = SkillLoader(
        skills_dir=settings.skills_dir,
        prompts_dir=settings.configs_dir / "prompts",
    )
    skills = loader.list_skills()
    assert "wechat-title-writer" in skills
    assert "gzh-design" in skills
    assert len(loader.load_skill("wechat-title-writer")) > 100
    assert len(loader.load_prompt("fact-check")) > 50


def test_trace_ledger_redacts_secrets_on_disk(tmp_path: Path) -> None:
    ledger = TraceLedger(
        thread_id="t-secret",
        run_dir=tmp_path / "t-secret",
        secrets=["super-secret-api-key"],
    )
    ledger.record(
        TraceEvent(
            trace_id=ledger.trace_id,
            thread_id="t-secret",
            node="write_node",
            event_type="error",
            status="error",
            detail={"error": "failed with key=super-secret-api-key"},
        )
    )
    raw = ledger.trace_path.read_text(encoding="utf-8")
    assert "super-secret-api-key" not in raw
