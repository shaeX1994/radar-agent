"""Thin LangGraph node implementations delegating all business logic to pure-Python core/."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langgraph.types import interrupt

from radar_agent.config import RadarSettings
from radar_agent.core.guardrails import split_long_paragraphs, validate_article
from radar_agent.core.json_utils import parse_frontmatter_markdown, parse_json_loose
from radar_agent.core.llm import AsyncLLMClient
from radar_agent.core.mock_scenarios import SAMPLE_EVIDENCE
from radar_agent.core.skills import SkillLoader
from radar_agent.core.tracer import TraceEvent, TraceLedger
from radar_agent.graph.state import RadarState
from radar_agent.rag.retriever import HybridKBRetriever
from radar_agent.tools.fact_check import FactChecker, FactCheckInput
from radar_agent.tools.renderer import RenderInput, WeChatRenderer
from radar_agent.tools.web_fetch import AsyncWebFetcher, WebFetchInput


@dataclass
class GraphDeps:
    settings: RadarSettings
    llm: AsyncLLMClient
    tracer: TraceLedger
    skills: SkillLoader
    run_dir: Path
    retriever: HybridKBRetriever | None = None
    fetcher: AsyncWebFetcher | None = None
    renderer: WeChatRenderer | None = None


def _record_node(
    deps: GraphDeps,
    node: str,
    t0: float,
    status: str = "ok",
    detail: dict[str, Any] | None = None,
) -> None:
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    deps.tracer.record(
        TraceEvent(
            trace_id=deps.tracer.trace_id,
            thread_id=deps.tracer.thread_id,
            node=node,
            event_type="node_end",
            latency_ms=elapsed_ms,
            status=status,  # type: ignore[arg-type]
            detail=detail or {},
        )
    )


def build_nodes(deps: GraphDeps) -> dict[str, Any]:
    """Bind pure-Python dependencies into thin async LangGraph node callables."""

    async def evidence_node(state: RadarState) -> dict[str, Any]:
        t0 = time.perf_counter()
        evidence = (state.get("evidence_md") or "").strip()
        kind = state.get("kind", "url")
        input_val = (state.get("input_value") or "").strip()
        missing_queries = list(state.get("missing_evidence_queries") or [])
        ev_retries = int(state.get("evidence_retry_count", 0))

        # Backtracking enrichment path: review_node detected an evidence_gap
        if missing_queries:
            ev_retries += 1
            additions: list[str] = []
            if deps.retriever is not None:
                for q in missing_queries[:2]:
                    resp = await deps.retriever.search(q, limit=2, mode="hybrid")
                    for hit in resp.results:
                        additions.append(
                            f"- 补充证据（{hit.title}）：{hit.core_claims or hit.snippet}\n"
                            f"  适用边界：{hit.boundaries or hit.conditions or '见原文'}"
                        )
            elif deps.settings.mock_mode:
                additions.append(
                    "- 补充对照证据（Mock 检索补全）：在短对话（<3 轮）场景下，"
                    "引入独立沙箱会额外增加冷启动与序列化开销，仅在长程多步任务中具正向收益。"
                )

            if additions:
                evidence = f"{evidence}\n\n## 补充证据（第 {ev_retries} 轮回流检索）\n" + "\n".join(
                    additions
                )
            (deps.run_dir / "evidence.md").write_text(evidence, encoding="utf-8")
            _record_node(
                deps,
                "evidence_node",
                t0,
                status="retry",
                detail={
                    "mode": "enrich",
                    "evidence_retry_count": ev_retries,
                    "queries": missing_queries,
                    "added_items": len(additions),
                },
            )
            return {
                "evidence_md": evidence,
                "evidence_valid": len(evidence) >= 80,
                "evidence_retry_count": ev_retries,
                "missing_evidence_queries": [],
                "failure_type": "none",
                "no_go_reason": "",
            }

        if not evidence:
            if deps.settings.mock_mode:
                if "insufficient" in input_val.lower() or "no_go" in input_val.lower():
                    evidence = ""
                else:
                    evidence = SAMPLE_EVIDENCE
            elif kind == "url" and input_val.startswith(("http://", "https://")):
                fetcher = deps.fetcher or AsyncWebFetcher()
                fetched = await fetcher.fetch(WebFetchInput(url=input_val))
                if fetched.ok and fetched.markdown:
                    evidence = (
                        f"# 证据包：{fetched.title}\n\n"
                        f"- 来源：{fetched.domain} · {fetched.published or '未知日期'}\n"
                        f"- URL：{fetched.url}\n\n"
                        f"## 原文摘录\n\n{fetched.markdown}\n"
                    )
            elif kind == "topic" and input_val and deps.retriever is not None:
                resp = await deps.retriever.search(input_val, limit=4, mode="hybrid")
                if resp.results:
                    sections = [f"# 主题证据包：{input_val}\n"]
                    for idx, hit in enumerate(resp.results, start=1):
                        sections.append(
                            f"## 证据 {idx}：{hit.title}\n"
                            f"- URL：{hit.url or hit.path}\n"
                            f"- 发布日期：{hit.published or '未标注'}\n"
                            f"- 核心结论：{hit.core_claims or hit.snippet}\n"
                            f"- 适用边界：{hit.boundaries or hit.conditions or '见原文'}\n"
                        )
                    evidence = "\n".join(sections)

        if len(evidence) < 80:
            reason = "证据包内容不足（<80字），触发 NO_GO 提前停机以避免模型凭常识编造。"
            _record_node(deps, "evidence_node", t0, status="no_go", detail={"reason": reason})
            return {
                "evidence_md": evidence,
                "evidence_valid": False,
                "no_go_reason": reason,
            }

        (deps.run_dir / "evidence.md").write_text(evidence, encoding="utf-8")
        _record_node(deps, "evidence_node", t0, detail={"chars": len(evidence), "kind": kind})
        return {
            "evidence_md": evidence,
            "evidence_valid": True,
            "no_go_reason": "",
        }

    async def topic_node(state: RadarState) -> dict[str, Any]:
        t0 = time.perf_counter()
        prompt = (
            f"请基于以下证据包，为方向「{state.get('direction', 'mechanism')}」确定一个清晰的技术写作角度，"
            "输出 JSON（字段：angle, target_reader, key_takeaway）。\n\n"
            f"{state['evidence_md']}"
        )
        resp = await deps.llm.complete(prompt, node="topic_node", tier="fast")
        parsed = parse_json_loose(resp.content)
        _record_node(deps, "topic_node", t0, detail={"angle": parsed.get("angle", "")})
        return {"selected_topic": parsed}

    async def write_node(state: RadarState) -> dict[str, Any]:
        t0 = time.perf_counter()
        angle = (state.get("selected_topic") or {}).get("angle", "")
        prompt = (
            "你必须严格只依据下方证据包写作，禁止引入证据包以外的任何数字或事实。\n"
            "请以 YAML front matter（含 summary 字段，40-120 字）+ Markdown 正文输出。\n"
            f"写作角度：{angle or '直击核心工程机制与边界'}\n\n"
            f"--- 证据包 ---\n{state['evidence_md']}"
        )
        resp = await deps.llm.complete(prompt, node="write_node", tier="strong")
        meta, body = parse_frontmatter_markdown(resp.content)
        summary = str(meta.get("summary", "")).strip()
        body = split_long_paragraphs(body)

        attempts = int(state.get("write_attempts", 0)) + 1
        (deps.run_dir / "article.draft.md").write_text(body, encoding="utf-8")
        _record_node(
            deps,
            "write_node",
            t0,
            detail={"body_chars": len(body), "write_attempts": attempts},
        )
        return {
            "draft_md": body,
            "summary": summary,
            "retry_count": state.get("retry_count", 0),
            "write_attempts": attempts,
        }

    async def review_node(state: RadarState) -> dict[str, Any]:
        t0 = time.perf_counter()
        draft = state.get("draft_md", "")
        summary = state.get("summary", "")
        evidence = state.get("evidence_md", "")

        # Layer 1: Zero-cost deterministic guardrails
        report = validate_article(draft, summary, evidence)
        if not report.passed:
            _record_node(
                deps,
                "review_node",
                t0,
                status="retry",
                detail={
                    "layer": "guardrail",
                    "issue_codes": [i.code for i in report.issues],
                    "hallucinated_numbers": report.hallucinated_numbers,
                },
            )
            return {
                "guardrail_passed": False,
                "guardrail_issues": [i.model_dump() for i in report.issues],
                "fact_check_passed": False,
                "fact_check_issues": [],
                "failure_type": "writing_issue",
                "missing_evidence_queries": [],
            }

        # Layer 2: Semantic Fact-Check (only runs if deterministic guardrails pass)
        checker = FactChecker(llm=deps.llm, skills=deps.skills)
        fc_res = await checker.check(FactCheckInput(draft_md=draft, evidence_md=evidence))

        _record_node(
            deps,
            "review_node",
            t0,
            status="ok" if fc_res.passed else "retry",
            detail={
                "layer": "fact_check",
                "passed": fc_res.passed,
                "failure_type": fc_res.failure_type,
                "confidence": fc_res.confidence,
                "issues": fc_res.issues,
            },
        )
        return {
            "guardrail_passed": True,
            "guardrail_issues": [],
            "fact_check_passed": fc_res.passed,
            "fact_check_issues": fc_res.issues,
            "failure_type": fc_res.failure_type,
            "missing_evidence_queries": fc_res.missing_evidence_queries,
        }

    async def revise_node(state: RadarState) -> dict[str, Any]:
        t0 = time.perf_counter()
        attempt = state.get("retry_count", 0) + 1
        issues_lines = [
            f"- [{it.get('code')}] {it.get('message')}"
            for it in state.get("guardrail_issues", [])
        ]
        issues_lines.extend(f"- [FACT_CHECK] {msg}" for msg in state.get("fact_check_issues", []))
        feedback = "\n".join(issues_lines)

        prompt = (
            f"这是第 {attempt} 轮 Reflection 精修。请严格根据以下机检/事实核验失败项修改成稿，"
            "绝不引入证据包之外的新数字，仍以 YAML front matter + Markdown 正文输出。\n\n"
            f"--- 失败项 ---\n{feedback}\n\n"
            f"--- 证据包 ---\n{state['evidence_md']}\n\n"
            f"--- 上一版成稿 ---\n{state['draft_md']}"
        )
        resp = await deps.llm.complete(
            prompt,
            node="revise_node",
            tier="strong",
            retry_attempt=attempt,
        )
        meta, body = parse_frontmatter_markdown(resp.content)
        new_summary = str(meta.get("summary", "")).strip() or state.get("summary", "")
        body = split_long_paragraphs(body)

        attempts = int(state.get("write_attempts", 0)) + 1
        _record_node(
            deps,
            "revise_node",
            t0,
            status="retry",
            detail={"attempt": attempt, "write_attempts": attempts},
        )
        return {
            "previous_draft_md": state.get("draft_md", ""),
            "draft_md": body,
            "summary": new_summary,
            "retry_count": attempt,
            "write_attempts": attempts,
        }

    async def title_node(state: RadarState) -> dict[str, Any]:
        t0 = time.perf_counter()
        skill_rules = ""
        try:
            skill_rules = deps.skills.load_skill("wechat-title-writer")
        except FileNotFoundError:
            skill_rules = "请生成 3 个 ≤24 字的中文技术文章标题，突出具体动作与可带走的方法。"

        prompt = (
            f"遵循以下标题规则，为正文产出 3 个候选标题与 1 个首选标题。\n"
            '输出 JSON：{"preferred": "...", "candidates": ["...", "...", "..."]}\n\n'
            f"--- Skill 规则 ---\n{skill_rules[:1800]}\n\n"
            f"--- 正文 ---\n{state['draft_md'][:2400]}"
        )
        resp = await deps.llm.complete(prompt, node="title_node", tier="fast")
        parsed = parse_json_loose(resp.content)
        candidates = [str(c) for c in parsed.get("candidates", [])]
        preferred = str(parsed.get("preferred", "")).strip() or (candidates[0] if candidates else "")

        _record_node(deps, "title_node", t0, detail={"preferred": preferred})
        return {
            "title_candidates": candidates,
            "final_title": preferred,
        }

    async def approval_node(state: RadarState) -> dict[str, Any]:
        t0 = time.perf_counter()
        cost = deps.tracer.summarize().model_dump()
        payload = {
            "thread_id": state.get("thread_id", deps.tracer.thread_id),
            "trace_id": deps.tracer.trace_id,
            "preferred_title": state.get("final_title", ""),
            "title_candidates": state.get("title_candidates", []),
            "summary": state.get("summary", ""),
            "cost_summary": cost,
            "instructions": "Resume with {'action': 'approve'|'edit_title'|'reject', 'title': '...'}",
        }
        decision = interrupt(payload)
        action = "approve"
        final_title = state.get("final_title", "")
        if isinstance(decision, dict):
            action = str(decision.get("action", "approve"))
            if action == "edit_title" and decision.get("title"):
                final_title = str(decision["title"]).strip()

        _record_node(
            deps,
            "approval_node",
            t0,
            status="ok" if action != "reject" else "blocked",
            detail={"action": action, "final_title": final_title},
        )
        return {
            "approval_decision": action,
            "final_title": final_title,
            "status": "rejected" if action == "reject" else "running",
            "cost_summary": deps.tracer.summarize().model_dump(),
        }

    async def publish_node(state: RadarState) -> dict[str, Any]:
        t0 = time.perf_counter()
        article_path = deps.run_dir / "article.md"
        meta_path = deps.run_dir / "card-meta.json"
        summary_path = deps.run_dir / "run-summary.json"

        article_path.write_text(state.get("draft_md", ""), encoding="utf-8")
        meta = {
            "title": state.get("final_title", ""),
            "alt_titles": state.get("title_candidates", []),
            "summary": state.get("summary", ""),
            "retry_count": state.get("retry_count", 0),
        }
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

        renderer = deps.renderer or WeChatRenderer(deps.settings.configs_dir / "wechat-style.json")
        rendered = renderer.render(
            RenderInput(
                article_md=state.get("draft_md", ""),
                title=state.get("final_title", ""),
                summary=state.get("summary", ""),
                out_dir=deps.run_dir,
            )
        )

        _record_node(
            deps,
            "publish_node",
            t0,
            detail={"article": str(article_path), "wechat_html": rendered.html_path},
        )
        cost = deps.tracer.summarize().model_dump()
        summary_path.write_text(
            json.dumps(
                {
                    "status": "published",
                    "thread_id": deps.tracer.thread_id,
                    "trace_id": deps.tracer.trace_id,
                    "final_title": state.get("final_title", ""),
                    "retry_count": state.get("retry_count", 0),
                    "cost_summary": cost,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return {
            "status": "published",
            "published_files": {
                "article": str(article_path),
                "meta": str(meta_path),
                "wechat_html": rendered.html_path,
                "wechat_preview": rendered.preview_path,
                "summary": str(summary_path),
                "trace": str(deps.tracer.trace_path),
            },
            "cost_summary": cost,
        }

    async def failsafe_node(state: RadarState) -> dict[str, Any]:
        t0 = time.perf_counter()
        write_attempts = int(state.get("write_attempts", 0))
        max_write_attempts = int(state.get("max_write_attempts", deps.settings.max_write_attempts))
        if state.get("no_go_reason"):
            reason = str(state["no_go_reason"])
        elif write_attempts >= max_write_attempts:
            reason = (
                f"触发全局写稿次数硬熔断 ({write_attempts}/{max_write_attempts})，"
                "已安全停机以防止双环嵌套消耗失控。"
            )
        elif state.get("failure_type") == "evidence_gap":
            reason = (
                f"证据补全环已达上限 ({state.get('evidence_retry_count', 0)}/"
                f"{state.get('max_evidence_retries', deps.settings.max_evidence_retries)})，"
                "仍缺少关键一手证据，已安全停机。"
            )
        else:
            reason = (
                f"超过最大 Reflection 重试次数 ({state.get('retry_count', 0)}/{state.get('max_retries', 2)})，"
                "仍有未解决的机检/事实核验问题，已安全停机并阻止发布。"
            )
        _record_node(deps, "failsafe_node", t0, status="blocked", detail={"reason": reason})
        cost = deps.tracer.summarize().model_dump()
        report_path = deps.run_dir / "failsafe-report.json"
        report_path.write_text(
            json.dumps(
                {
                    "status": "failsafe_stopped",
                    "reason": reason,
                    "guardrail_issues": state.get("guardrail_issues", []),
                    "fact_check_issues": state.get("fact_check_issues", []),
                    "cost_summary": cost,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return {
            "status": "failsafe_stopped",
            "failsafe_reason": reason,
            "published_files": {
                "failsafe_report": str(report_path),
                "trace": str(deps.tracer.trace_path),
            },
            "cost_summary": cost,
        }

    return {
        "evidence_node": evidence_node,
        "topic_node": topic_node,
        "write_node": write_node,
        "review_node": review_node,
        "revise_node": revise_node,
        "title_node": title_node,
        "approval_node": approval_node,
        "publish_node": publish_node,
        "failsafe_node": failsafe_node,
    }
