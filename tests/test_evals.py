"""Tests for L1 RAG and L2 E2E evaluation runners and quality gates."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.asyncio
async def test_l2_e2e_eval_passes_all_quality_gates() -> None:
    root = Path(__file__).resolve().parents[1]
    mod = _load_module(root / "evals" / "run_e2e_eval.py", "run_e2e_eval")
    result = await mod.evaluate_e2e(root / "evals" / "datasets" / "e2e_cases.json")

    assert result["all_gates_passed"] is True
    assert result["metrics"]["numeric_hallucination_intercept_rate"] == 1.0
    assert result["metrics"]["reflection_self_fix_rate"] == 1.0
    assert result["metrics"]["no_go_zero_spend_accuracy"] == 1.0
    assert result["metrics"]["routing_cost_saving_pct"] >= 10.0


@pytest.mark.asyncio
async def test_l1_kb_eval_computes_metrics_and_gates(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    mod = _load_module(root / "evals" / "run_kb_eval.py", "run_kb_eval")

    cards_dir = tmp_path / "cards"
    cards_dir.mkdir()
    (cards_dir / "2026-12-11-decoupling-brain-from-hands.md").write_text(
        """---
title: 解耦大脑与双手：长程 Agent 沙箱架构
url: https://www.anthropic.com/engineering/decoupling-brain-from-hands
published: 2026-12-11
volatility: evergreen
actionability: 5
tags: [Harness, Agent Architecture]
---

# 解耦大脑与双手

## 核心结论
把推理循环与沙箱执行解耦，实现长时间任务断点续跑。

## 适用边界
仅适用于长程任务。
""",
        encoding="utf-8",
    )
    mini_queries = tmp_path / "queries.json"
    mini_queries.write_text(
        """{
  "version": "1",
  "pass_gates": {
    "min_top3_hit_rate": 1.0,
    "max_low_actionability_rate": 0.0,
    "max_release_announcement_rate": 0.05,
    "min_completeness_rate": 1.0,
    "max_lexical_p95_ms": 1500
  },
  "queries": [
    {
      "id": "Q01",
      "category": "Agent 架构",
      "query": "如何执行长时间任务",
      "top_k_target": 2,
      "expected_patterns": ["decoupling-brain-from-hands"],
      "must_hit_patterns": ["decoupling-brain-from-hands"],
      "must_hit_top_k": 2
    }
  ]
}""",
        encoding="utf-8",
    )

    result = await mod.evaluate_kb(
        queries_path=mini_queries,
        cards_dir=cards_dir,
        db_path=tmp_path / "kb.sqlite",
        mode="lexical",
    )
    assert result["all_gates_passed"] is True
    assert result["metrics"]["top_k_hit_rate"] == 1.0
    assert result["metrics"]["q1_passed"] is True
