"""End-to-end LangGraph StateGraph tests: Reflection fix, NO_GO failsafe, and HITL resume."""

from __future__ import annotations

from pathlib import Path

import pytest
from langgraph.types import Command

from radar_agent.config import RadarSettings
from radar_agent.core.llm import AsyncLLMClient
from radar_agent.core.mock_scenarios import build_mock_responder
from radar_agent.core.skills import SkillLoader
from radar_agent.core.tracer import TraceLedger
from radar_agent.graph.nodes import GraphDeps
from radar_agent.graph.workflow import build_radar_graph, open_checkpointer


def _make_deps(
    tmp_path: Path,
    thread_id: str,
    scenario: str,
    max_retries: int = 2,
) -> tuple[RadarSettings, GraphDeps, TraceLedger]:
    settings = RadarSettings(
        mock_mode=True,
        max_retries=max_retries,
        runs_dir=tmp_path / "runs",
        checkpoint_db=tmp_path / "runs" / "checkpoints.sqlite",
    )
    run_dir = settings.resolved_runs_dir() / thread_id
    tracer = TraceLedger(thread_id=thread_id, run_dir=run_dir)
    llm = AsyncLLMClient(
        settings=settings,
        tracer=tracer,
        mock_responder=build_mock_responder(scenario),
    )
    skills = SkillLoader(
        skills_dir=settings.skills_dir,
        prompts_dir=settings.configs_dir / "prompts",
    )
    deps = GraphDeps(
        settings=settings,
        llm=llm,
        tracer=tracer,
        skills=skills,
        run_dir=run_dir,
    )
    return settings, deps, tracer


@pytest.mark.asyncio
async def test_reflection_catches_hallucination_fixes_and_resumes_hitl(tmp_path: Path) -> None:
    thread_id = "test-reflection-hitl"
    settings, deps, tracer = _make_deps(tmp_path, thread_id, scenario="hallucination_then_fix")
    async with open_checkpointer(settings.resolved_checkpoint_db()) as checkpointer:
        graph = build_radar_graph(deps, checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        initial = {
            "thread_id": thread_id,
            "trace_id": tracer.trace_id,
            "kind": "url",
            "input_value": "https://www.anthropic.com/engineering/decoupling-brain-from-hands",
            "direction": "mechanism",
            "status": "running",
            "retry_count": 0,
            "max_retries": 2,
        }
        # Phase A: runs until HITL approval interrupt (after 1 Reflection self-fix)
        res1 = await graph.ainvoke(initial, config=config)
        assert "__interrupt__" in res1
        interrupt_val = res1["__interrupt__"][0].value
        assert interrupt_val["preferred_title"]
        assert len(interrupt_val["title_candidates"]) == 3

        # Phase B: resume from SQLite checkpoint with custom title edit
        res2 = await graph.ainvoke(
            Command(resume={"action": "edit_title", "title": "人工定稿标题：长程 Agent 解耦实践"}),
            config=config,
        )
        assert res2["status"] == "published"
        assert res2["retry_count"] == 1
        assert res2["final_title"] == "人工定稿标题：长程 Agent 解耦实践"
        assert Path(res2["published_files"]["article"]).is_file()
        assert Path(res2["published_files"]["trace"]).is_file()
        assert "99.4%" not in Path(res2["published_files"]["article"]).read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_insufficient_evidence_triggers_no_go_without_llm_spend(tmp_path: Path) -> None:
    thread_id = "test-no-go"
    settings, deps, tracer = _make_deps(tmp_path, thread_id, scenario="happy_path")
    async with open_checkpointer(settings.resolved_checkpoint_db()) as checkpointer:
        graph = build_radar_graph(deps, checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        res = await graph.ainvoke(
            {
                "thread_id": thread_id,
                "trace_id": tracer.trace_id,
                "kind": "url",
                "input_value": "https://example.com/insufficient",
                "status": "running",
                "retry_count": 0,
                "max_retries": 2,
            },
            config=config,
        )
        assert res["status"] == "failsafe_stopped"
        assert "NO_GO" in res["failsafe_reason"]
        assert tracer.summarize().llm_calls == 0
        assert tracer.summarize().total_cost_usd == 0.0


@pytest.mark.asyncio
async def test_persistent_hallucination_stops_at_max_retries_failsafe(tmp_path: Path) -> None:
    thread_id = "test-max-retries"
    settings, deps, tracer = _make_deps(
        tmp_path,
        thread_id,
        scenario="persistent_hallucination",
        max_retries=2,
    )
    async with open_checkpointer(settings.resolved_checkpoint_db()) as checkpointer:
        graph = build_radar_graph(deps, checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        res = await graph.ainvoke(
            {
                "thread_id": thread_id,
                "trace_id": tracer.trace_id,
                "kind": "url",
                "input_value": "https://www.anthropic.com/engineering/decoupling-brain-from-hands",
                "status": "running",
                "retry_count": 0,
                "max_retries": 2,
            },
            config=config,
        )
        assert res["status"] == "failsafe_stopped"
        assert res["retry_count"] == 2
        assert Path(res["published_files"]["failsafe_report"]).is_file()


@pytest.mark.asyncio
async def test_evidence_gap_backtracks_to_evidence_node_and_enriches(tmp_path: Path) -> None:
    thread_id = "test-evidence-gap"
    settings, deps, tracer = _make_deps(tmp_path, thread_id, scenario="evidence_gap_then_enrich")
    async with open_checkpointer(settings.resolved_checkpoint_db()) as checkpointer:
        graph = build_radar_graph(deps, checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        res1 = await graph.ainvoke(
            {
                "thread_id": thread_id,
                "trace_id": tracer.trace_id,
                "kind": "url",
                "input_value": "https://www.anthropic.com/engineering/decoupling-brain-from-hands",
                "status": "running",
                "retry_count": 0,
                "max_retries": 2,
                "evidence_retry_count": 0,
                "max_evidence_retries": 1,
                "write_attempts": 0,
                "max_write_attempts": 4,
            },
            config=config,
        )
        assert "__interrupt__" in res1
        res2 = await graph.ainvoke(Command(resume={"action": "approve"}), config=config)
        assert res2["status"] == "published"
        assert res2["evidence_retry_count"] == 1
        assert res2["write_attempts"] == 2
        enriched_ev = (deps.run_dir / "evidence.md").read_text(encoding="utf-8")
        assert "补充证据" in enriched_ev


@pytest.mark.asyncio
async def test_global_write_circuit_breaker_stops_before_loop_explosion(tmp_path: Path) -> None:
    thread_id = "test-write-breaker"
    settings, deps, tracer = _make_deps(
        tmp_path,
        thread_id,
        scenario="persistent_hallucination",
        max_retries=5,
    )
    async with open_checkpointer(settings.resolved_checkpoint_db()) as checkpointer:
        graph = build_radar_graph(deps, checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        res = await graph.ainvoke(
            {
                "thread_id": thread_id,
                "trace_id": tracer.trace_id,
                "kind": "url",
                "input_value": "https://www.anthropic.com/engineering/decoupling-brain-from-hands",
                "status": "running",
                "retry_count": 0,
                "max_retries": 5,
                "evidence_retry_count": 0,
                "max_evidence_retries": 2,
                "write_attempts": 0,
                "max_write_attempts": 2,
            },
            config=config,
        )
        assert res["status"] == "failsafe_stopped"
        assert res["write_attempts"] == 2
        assert "全局写稿次数硬熔断" in res["failsafe_reason"]
