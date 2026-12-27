"""Unit tests for Hybrid RAG indexer, RRF retriever, temporal decay, and offline fallback."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from radar_agent.config import RadarSettings
from radar_agent.core.llm import AsyncLLMClient
from radar_agent.rag.indexer import HybridKBIndexer, normalize_url_key
from radar_agent.rag.retriever import HybridKBRetriever, compute_temporal_factor


def _write_sample_cards(cards_dir: Path) -> None:
    cards_dir.mkdir(parents=True, exist_ok=True)
    (cards_dir / "2026-12-11-decoupling-brain-from-hands.md").write_text(
        """---
title: 解耦大脑与双手：长程 Agent 沙箱架构
url: https://www.anthropic.com/engineering/decoupling-brain-from-hands
published: 2026-12-11
volatility: evergreen
actionability: 5
tags: [Harness, Agent Architecture, 异常恢复]
---

# 解耦大脑与双手

## 核心结论
把长程 Agent 的推理循环与沙箱执行解耦，可将断点续跑成功率提升至 93%。

## 适用边界
仅适用于超过 10 轮工具调用的长程任务。
""",
        encoding="utf-8",
    )
    (cards_dir / "2026-12-10-low-action-announcement.md").write_text(
        """---
title: 某模型发布公告
url: https://example.com/release-notes
published: 2026-12-10
doc_type: release_announcement
volatility: ephemeral
actionability: 2
tags: [公告]
---

# 发布公告
今天发布了新版本，支持长时间任务。
""",
        encoding="utf-8",
    )
    (cards_dir / "2026-12-12-context-engineering.md").write_text(
        """---
title: Context Engineering 防止上下文腐烂
url: https://www.anthropic.com/engineering/context-engineering
published: 2026-12-12
volatility: evergreen
actionability: 5
tags: [Context Engineering, 上下文压缩]
---

# Context Engineering

## 核心做法
通过渐进式披露与定期 compaction 避免多轮工具调用中的上下文腐烂（Context Rot）。

## 适用边界
需要保留原始工具错误摘要以便排障。
""",
        encoding="utf-8",
    )


def test_normalize_url_key_strips_tracking_only() -> None:
    u1 = "https://aistudio.google.com/docs/thinking?generate-content=true&hl=zh-cn"
    u2 = "https://aistudio.google.com/docs/thinking"
    assert normalize_url_key(u1) == normalize_url_key(u2)
    u3 = "https://qwen.ai/blog?id=abc123&utm_source=x"
    assert normalize_url_key(u3) == "https://qwen.ai/blog?id=abc123"


def test_temporal_decay_respects_volatility_floor() -> None:
    ref = date(2026, 12, 27)
    evergreen_old = compute_temporal_factor("2020-01-01", "evergreen", today=ref)
    ephemeral_old = compute_temporal_factor("2020-01-01", "ephemeral", today=ref)
    assert evergreen_old >= 0.90
    assert ephemeral_old < 0.25


@pytest.mark.asyncio
async def test_indexer_idempotency_and_lexical_actionability_filter(tmp_path: Path) -> None:
    cards_dir = tmp_path / "cards"
    _write_sample_cards(cards_dir)
    db_path = tmp_path / "kb.sqlite"

    indexer = HybridKBIndexer(db_path)
    stats1 = await indexer.index_directory(cards_dir)
    assert stats1 == {"total_files": 3, "indexed": 3, "skipped": 0}

    stats2 = await indexer.index_directory(cards_dir)
    assert stats2 == {"total_files": 3, "indexed": 0, "skipped": 3}

    retriever = HybridKBRetriever(db_path)
    resp = await retriever.search("如何执行长时间任务", mode="lexical", min_actionability=3)
    assert resp.effective_mode == "lexical"
    assert len(resp.results) >= 1
    assert resp.results[0].doc_id == "2026-12-11-decoupling-brain-from-hands"
    # Low-actionability release announcement must be filtered out
    assert all(hit.actionability >= 3 for hit in resp.results)


@pytest.mark.asyncio
async def test_hybrid_search_rrf_and_graceful_degradation(tmp_path: Path) -> None:
    cards_dir = tmp_path / "cards"
    _write_sample_cards(cards_dir)
    db_path = tmp_path / "kb.sqlite"

    async def fake_embed(text: str) -> list[float]:
        if "上下文" in text or "Context" in text:
            return [0.0, 1.0, 0.0]
        return [1.0, 0.0, 0.0]

    indexer = HybridKBIndexer(db_path)
    await indexer.index_directory(cards_dir, embedder=fake_embed)

    # 1. Hybrid RRF succeeds when embedder is healthy
    retriever = HybridKBRetriever(db_path, embedder=fake_embed)
    resp = await retriever.search("上下文腐烂怎么解决", mode="hybrid")
    assert resp.effective_mode == "hybrid"
    assert resp.results[0].doc_id == "2026-12-12-context-engineering"
    assert resp.results[0].vector_rank == 1

    # 2. Embedding failure gracefully degrades to offline lexical mode
    async def broken_embed(text: str) -> list[float]:
        raise RuntimeError("embedding API timeout")

    degraded = HybridKBRetriever(db_path, embedder=broken_embed)
    resp_deg = await degraded.search("上下文腐烂怎么解决", mode="hybrid")
    assert resp_deg.effective_mode == "lexical"
    assert resp_deg.results[0].doc_id == "2026-12-12-context-engineering"


@pytest.mark.asyncio
async def test_listwise_rerank_reorders_candidates(tmp_path: Path) -> None:
    cards_dir = tmp_path / "cards"
    _write_sample_cards(cards_dir)
    db_path = tmp_path / "kb.sqlite"
    await HybridKBIndexer(db_path).index_directory(cards_dir)

    settings = RadarSettings(mock_mode=True, runs_dir=tmp_path)
    llm = AsyncLLMClient(
        settings=settings,
        mock_responder=lambda node, prompt, model: json.dumps(
            {
                "order": [
                    "2026-12-12-context-engineering",
                    "2026-12-11-decoupling-brain-from-hands",
                ]
            }
        ),
    )
    retriever = HybridKBRetriever(db_path, llm_client=llm)
    resp = await retriever.search("Agent 架构与上下文", mode="lexical", rerank=True)
    assert resp.reranked is True
    assert resp.results[0].doc_id == "2026-12-12-context-engineering"
