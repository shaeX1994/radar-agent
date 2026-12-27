"""Regression tests for deterministic article guardrails (migrated & expanded from guardrails.ps1)."""

from __future__ import annotations

from radar_agent.core.guardrails import (
    check_numeric_grounding,
    split_long_paragraphs,
    validate_article,
)

VALID_EVIDENCE = "证据：实测会话恢复耗时降低 42%，断点续跑成功率从 68% 提升至 93%，共测试 120 个任务。"
VALID_SUMMARY = "本文拆解长程 Agent 解耦大脑与双手的工程实践，结合实测数据说明会话恢复耗时与续跑成功率的收益及适用边界。"


def test_split_long_paragraphs_preserves_bold_pairs_and_closes_semicolon() -> None:
    para = (
        "如果老测试用了 **进程内内存模拟**，非得跟着业务代码一起重写，"
        "那在合并代码前就必须死卡断言审查，挨个看断言有没有被删掉或放宽；"
        "要么就先花时间把老测试改成进程外黑盒契约测试，改完再动业务代码，避免测试和实现同时失控。"
    )
    out = split_long_paragraphs(para, soft_limit=80, hard_limit=100)
    parts = out.split("\n\n")
    assert len(parts) == 2
    assert parts[0].endswith("。")
    assert parts[0].count("**") % 2 == 0
    assert parts[1].count("**") % 2 == 0


def test_numeric_hallucination_is_caught_deterministically() -> None:
    article = (
        "# 长程 Agent 解耦复盘\n\n"
        "实测会话恢复耗时降低 42%，并且模型吞吐量凭空暴涨 98.7%。\n\n"
        "---\n\n## 来源\n\n1. Anthropic · 2026-12-11 · [Demo](https://example.com/12345)\n"
    )
    hallucinated = check_numeric_grounding(article, VALID_EVIDENCE)
    assert "98.7%" in hallucinated
    assert "42%" not in hallucinated

    report = validate_article(article, VALID_SUMMARY, VALID_EVIDENCE)
    assert not report.passed
    assert any(it.code == "NUMERIC_HALLUCINATION" for it in report.issues)


def test_forbidden_elements_blockquote_table_and_inline_url_fail_gate() -> None:
    article = (
        "# 标题\n\n"
        "> 禁用引用块\n\n"
        "| col1 | col2 |\n| --- | --- |\n\n"
        "正文出现外链 https://example.com/bad\n"
    )
    report = validate_article(article, VALID_SUMMARY, VALID_EVIDENCE)
    codes = {it.code for it in report.issues}
    assert "FORBIDDEN_BLOCKQUOTE" in codes
    assert "FORBIDDEN_TABLE" in codes
    assert "FORBIDDEN_INLINE_URL" in codes


def test_valid_grounded_article_passes_all_guardrails() -> None:
    article = (
        "# 长程 Agent 怎么防崩\n\n"
        "把 **推理循环** 与 **工具沙箱** 解耦后，会话恢复耗时降低 42%，"
        "在 120 个长程任务里续跑成功率从 68% 提升至 93%。\n\n"
        "---\n\n## 来源\n\n1. Anthropic · 2026-12-11 · [Demo](https://example.com)\n"
    )
    report = validate_article(article, VALID_SUMMARY, VALID_EVIDENCE)
    assert report.passed
    assert report.issues == []
