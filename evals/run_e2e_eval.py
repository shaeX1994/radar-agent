"""L2 End-to-End Agent Evaluation: Guardrails, Reflection Self-Fix, NO_GO, and Cost Routing.

Runs deterministic offline scenarios against the full LangGraph StateGraph + AsyncSqliteSaver
and compares Routed (fast+strong) vs All-Strong Baseline token costs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from langgraph.types import Command

from radar_agent.config import RadarSettings
from radar_agent.core.llm import AsyncLLMClient
from radar_agent.core.mock_scenarios import build_mock_responder
from radar_agent.core.skills import SkillLoader
from radar_agent.core.tracer import TraceLedger, load_trace_file
from radar_agent.graph.nodes import GraphDeps
from radar_agent.graph.workflow import build_radar_graph, open_checkpointer


async def _run_single_case(case: dict[str, Any], work_dir: Path) -> dict[str, Any]:
    thread_id = f"eval-{case['id'].lower()}"
    max_retries = int(case.get("max_retries", 2))
    max_ev_retries = int(case.get("max_evidence_retries", 1))
    max_write_attempts = int(case.get("max_write_attempts", 4))
    settings = RadarSettings(
        mock_mode=True,
        max_retries=max_retries,
        max_evidence_retries=max_ev_retries,
        max_write_attempts=max_write_attempts,
        runs_dir=work_dir / "runs",
        checkpoint_db=work_dir / "runs" / f"{thread_id}.sqlite",
    )
    run_dir = settings.resolved_runs_dir() / thread_id
    tracer = TraceLedger(thread_id=thread_id, run_dir=run_dir)
    llm = AsyncLLMClient(
        settings=settings,
        tracer=tracer,
        mock_responder=build_mock_responder(case["scenario"]),
    )
    skills = SkillLoader(settings.skills_dir, settings.configs_dir / "prompts")
    deps = GraphDeps(
        settings=settings,
        llm=llm,
        tracer=tracer,
        skills=skills,
        run_dir=run_dir,
    )

    async with open_checkpointer(settings.resolved_checkpoint_db()) as checkpointer:
        graph = build_radar_graph(deps, checkpointer=checkpointer)
        config = {"configurable": {"thread_id": thread_id}}
        initial = {
            "thread_id": thread_id,
            "trace_id": tracer.trace_id,
            "kind": case["kind"],
            "input_value": case["input_value"],
            "direction": "mechanism",
            "status": "running",
            "retry_count": 0,
            "max_retries": max_retries,
            "evidence_retry_count": 0,
            "max_evidence_retries": max_ev_retries,
            "write_attempts": 0,
            "max_write_attempts": max_write_attempts,
        }
        res = await graph.ainvoke(initial, config=config)
        hitl_triggered = "__interrupt__" in res
        if hitl_triggered:
            action = case.get("hitl_action", "approve")
            res = await graph.ainvoke(Command(resume={"action": action}), config=config)

    events = load_trace_file(tracer.trace_path)
    summary = tracer.summarize()

    # Check if deterministic guardrail intercepted numeric hallucination at least once
    intercepted_hallucination = any(
        ev.node == "review_node"
        and ev.status == "retry"
        and "NUMERIC_HALLUCINATION" in ev.detail.get("issue_codes", [])
        for ev in events
    )
    # Estimate all-strong baseline cost using mock-strong pricing for all LLM calls
    registry = settings.load_models_registry()
    all_strong_cost = 0.0
    for ev in events:
        if ev.event_type == "llm_call":
            all_strong_cost += registry.estimate_cost_usd(
                "mock-strong", ev.prompt_tokens, ev.completion_tokens
            )
    all_strong_cost = round(all_strong_cost, 6)

    actual_status = str(res.get("status", ""))
    actual_retries = int(res.get("retry_count", 0))
    actual_ev_retries = int(res.get("evidence_retry_count", 0))
    actual_writes = int(res.get("write_attempts", 0))
    ev_ok = (
        "expected_evidence_retries" not in case
        or actual_ev_retries == int(case["expected_evidence_retries"])
    )
    writes_ok = (
        "expected_write_attempts" not in case
        or actual_writes == int(case["expected_write_attempts"])
    )
    passed = (
        actual_status == case["expected_status"]
        and actual_retries == int(case["expected_retries"])
        and ev_ok
        and writes_ok
    )

    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "expected_status": case["expected_status"],
        "actual_status": actual_status,
        "expected_retries": case["expected_retries"],
        "actual_retries": actual_retries,
        "actual_evidence_retries": actual_ev_retries,
        "actual_write_attempts": actual_writes,
        "hitl_triggered": hitl_triggered,
        "intercepted_hallucination": intercepted_hallucination,
        "llm_calls": summary.llm_calls,
        "routed_cost_usd": summary.total_cost_usd,
        "all_strong_cost_usd": all_strong_cost,
        "latency_ms": summary.total_latency_ms,
    }


async def evaluate_e2e(cases_path: Path) -> dict[str, Any]:
    suite = json.loads(cases_path.read_text(encoding="utf-8"))
    records: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="radar-e2e-eval-") as tmp:
        work_dir = Path(tmp)
        for case in suite["cases"]:
            rec = await _run_single_case(case, work_dir)
            records.append(rec)

    hallucination_cases = [
        r for r in records if r["category"] in ("hallucination_reflection", "routing_and_reflection", "failsafe")
    ]
    intercept_rate = (
        sum(1 for r in hallucination_cases if r["intercepted_hallucination"]) / len(hallucination_cases)
        if hallucination_cases
        else 1.0
    )

    reflection_cases = [
        r for r in records if r["category"] in ("hallucination_reflection", "routing_and_reflection")
    ]
    reflection_fix_rate = (
        sum(1 for r in reflection_cases if r["passed"]) / len(reflection_cases)
        if reflection_cases
        else 1.0
    )

    no_go_cases = [r for r in records if r["category"] == "no_go"]
    no_go_acc = (
        sum(1 for r in no_go_cases if r["passed"] and r["llm_calls"] == 0) / len(no_go_cases)
        if no_go_cases
        else 1.0
    )

    failsafe_cases = [r for r in records if r["category"] == "failsafe"]
    failsafe_rate = (
        sum(1 for r in failsafe_cases if r["passed"]) / len(failsafe_cases)
        if failsafe_cases
        else 1.0
    )

    # Compare routing cost savings on daily mode (topic + title routed to fast tier)
    daily_cases = [r for r in records if r["category"] == "routing_and_reflection"]
    total_routed = sum(r["routed_cost_usd"] for r in daily_cases)
    total_strong = sum(r["all_strong_cost_usd"] for r in daily_cases)
    saving_pct = (
        round(((total_strong - total_routed) / total_strong) * 100.0, 2)
        if total_strong > 0
        else 0.0
    )

    gates_cfg = suite.get("pass_gates", {})
    gates = {
        "all_cases_passed": all(r["passed"] for r in records),
        "hallucination_intercept_ok": intercept_rate >= float(
            gates_cfg.get("min_numeric_hallucination_intercept_rate", 1.0)
        ),
        "reflection_fix_ok": reflection_fix_rate >= float(
            gates_cfg.get("min_reflection_fix_rate", 1.0)
        ),
        "no_go_zero_spend_ok": no_go_acc >= float(gates_cfg.get("min_no_go_accuracy", 1.0)),
        "failsafe_stop_ok": failsafe_rate >= float(gates_cfg.get("min_failsafe_stop_rate", 1.0)),
        "routing_cost_saving_ok": saving_pct >= float(
            gates_cfg.get("min_routing_cost_saving_pct", 10.0)
        ),
    }

    return {
        "suite": "L2_E2E_AGENT_GUARDRAILS_AND_COST",
        "metrics": {
            "total_cases": len(records),
            "passed_cases": sum(1 for r in records if r["passed"]),
            "numeric_hallucination_intercept_rate": round(intercept_rate, 4),
            "reflection_self_fix_rate": round(reflection_fix_rate, 4),
            "no_go_zero_spend_accuracy": round(no_go_acc, 4),
            "failsafe_stop_rate": round(failsafe_rate, 4),
            "daily_routed_cost_usd": round(total_routed, 6),
            "daily_all_strong_cost_usd": round(total_strong, 6),
            "routing_cost_saving_pct": saving_pct,
        },
        "gates": gates,
        "all_gates_passed": all(gates.values()),
        "records": records,
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                continue

    parser = argparse.ArgumentParser(description="Run L2 E2E Agent evaluation suite")
    parser.add_argument("--cases", default="evals/datasets/e2e_cases.json")
    parser.add_argument("--out", default="")
    parser.add_argument("--fail-on-gate", action="store_true")
    args = parser.parse_args(argv)

    result = asyncio.run(evaluate_e2e(Path(args.cases)))
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    print(rendered)

    if args.fail_on_gate and not result["all_gates_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
