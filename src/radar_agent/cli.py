"""CLI entrypoint for radar-agent: run, resume (HITL), and trace-report."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from langgraph.types import Command

from radar_agent.config import RadarSettings
from radar_agent.core.llm import AsyncLLMClient
from radar_agent.core.mock_scenarios import build_mock_responder
from radar_agent.core.skills import SkillLoader
from radar_agent.core.tracer import TraceLedger, load_trace_file, summarize_trace_events
from radar_agent.graph.nodes import GraphDeps
from radar_agent.graph.workflow import build_radar_graph, open_checkpointer
from radar_agent.rag.indexer import HybridKBIndexer
from radar_agent.rag.retriever import HybridKBRetriever
from radar_agent.tools.renderer import WeChatRenderer
from radar_agent.tools.web_fetch import AsyncWebFetcher


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                continue


def _build_deps(
    settings: RadarSettings,
    thread_id: str,
    scenario: str,
) -> tuple[GraphDeps, TraceLedger]:
    run_dir = settings.resolved_runs_dir() / thread_id
    tracer = TraceLedger(
        thread_id=thread_id,
        run_dir=run_dir,
        secrets=settings.secrets_list(),
    )
    responder = build_mock_responder(scenario) if settings.mock_mode else None
    llm = AsyncLLMClient(settings=settings, tracer=tracer, mock_responder=responder)
    skills = SkillLoader(
        skills_dir=settings.skills_dir,
        prompts_dir=settings.configs_dir / "prompts",
    )
    kb_db = settings.resolved_kb_db()
    retriever = HybridKBRetriever(kb_db, llm_client=llm) if kb_db.is_file() else None
    deps = GraphDeps(
        settings=settings,
        llm=llm,
        tracer=tracer,
        skills=skills,
        run_dir=run_dir,
        retriever=retriever,
        fetcher=AsyncWebFetcher(),
        renderer=WeChatRenderer(settings.configs_dir / "wechat-style.json"),
    )
    return deps, tracer


async def _cmd_run(args: argparse.Namespace) -> int:
    settings = RadarSettings(mock_mode=args.mock)
    thread_id = args.thread_id or f"run-{uuid.uuid4().hex[:8]}"
    deps, tracer = _build_deps(settings, thread_id, args.scenario)
    async with open_checkpointer(settings.resolved_checkpoint_db()) as checkpointer:
        graph = build_radar_graph(deps, checkpointer=checkpointer)
        evidence_md = ""
        if args.evidence and Path(args.evidence).is_file():
            evidence_md = Path(args.evidence).read_text(encoding="utf-8")

        initial_state = {
            "thread_id": thread_id,
            "trace_id": tracer.trace_id,
            "kind": args.kind,
            "input_value": args.input or "",
            "direction": args.direction,
            "status": "running",
            "evidence_md": evidence_md,
            "retry_count": 0,
            "max_retries": settings.max_retries,
            "evidence_retry_count": 0,
            "max_evidence_retries": settings.max_evidence_retries,
            "write_attempts": 0,
            "max_write_attempts": settings.max_write_attempts,
        }
        config = {"configurable": {"thread_id": thread_id}}
        result = await graph.ainvoke(initial_state, config=config)

        if "__interrupt__" in result:
            interrupt_payload = result["__interrupt__"][0].value
            print(
                json.dumps(
                    {
                        "status": "awaiting_approval",
                        "thread_id": thread_id,
                        "interrupt": interrupt_payload,
                        "next_command": (
                            f"radar-agent resume --thread-id {thread_id} --action approve"
                            + (" --mock" if args.mock else "")
                        ),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        print(
            json.dumps(
                {
                    "status": result.get("status", "done"),
                    "thread_id": thread_id,
                    "failsafe_reason": result.get("failsafe_reason", ""),
                    "published_files": result.get("published_files", {}),
                    "cost_summary": result.get("cost_summary", tracer.summarize().model_dump()),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0


async def _cmd_resume(args: argparse.Namespace) -> int:
    settings = RadarSettings(mock_mode=args.mock)
    deps, tracer = _build_deps(settings, args.thread_id, args.scenario)
    async with open_checkpointer(settings.resolved_checkpoint_db()) as checkpointer:
        graph = build_radar_graph(deps, checkpointer=checkpointer)
        config = {"configurable": {"thread_id": args.thread_id}}
        resume_payload: dict[str, Any] = {"action": args.action}
        if args.title:
            resume_payload["title"] = args.title
        result = await graph.ainvoke(Command(resume=resume_payload), config=config)
        print(
            json.dumps(
                {
                    "status": result.get("status", "done"),
                    "thread_id": args.thread_id,
                    "final_title": result.get("final_title", ""),
                    "published_files": result.get("published_files", {}),
                    "cost_summary": result.get("cost_summary", tracer.summarize().model_dump()),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0


def _cmd_trace_report(args: argparse.Namespace) -> int:
    path = Path(args.trace_file)
    events = load_trace_file(path)
    summary = summarize_trace_events(events)
    print(summary.model_dump_json(indent=2))
    return 0


async def _cmd_kb_index(args: argparse.Namespace) -> int:
    settings = RadarSettings()
    db_path = Path(args.db) if args.db else settings.resolved_kb_db()
    indexer = HybridKBIndexer(db_path=db_path)
    stats = await indexer.index_directory(Path(args.cards_dir), force=args.force)
    print(json.dumps({"db": str(db_path), **stats}, ensure_ascii=False, indent=2))
    return 0


async def _cmd_kb_search(args: argparse.Namespace) -> int:
    settings = RadarSettings(mock_mode=args.mock)
    db_path = Path(args.db) if args.db else settings.resolved_kb_db()
    llm = AsyncLLMClient(settings=settings) if args.rerank else None
    retriever = HybridKBRetriever(db_path=db_path, llm_client=llm)
    resp = await retriever.search(
        args.query,
        limit=args.limit,
        mode=args.mode,
        min_actionability=args.min_actionability,
        rerank=args.rerank,
    )
    print(resp.model_dump_json(indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="radar-agent", description="AI Practice Radar Agent CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Start a new Agent workflow run")
    p_run.add_argument("--kind", choices=["url", "topic", "daily", "article"], default="url")
    p_run.add_argument("--input", default="https://www.anthropic.com/engineering/decoupling-brain-from-hands")
    p_run.add_argument("--direction", default="mechanism")
    p_run.add_argument("--evidence", default="", help="Optional path to pre-built evidence.md")
    p_run.add_argument("--thread-id", default="", help="Optional thread ID for checkpointing")
    p_run.add_argument("--mock", action="store_true", help="Run fully offline with deterministic mock LLM")
    p_run.add_argument(
        "--scenario",
        choices=[
            "happy_path",
            "hallucination_then_fix",
            "persistent_hallucination",
            "evidence_gap_then_enrich",
        ],
        default="hallucination_then_fix",
    )

    p_res = sub.add_parser("resume", help="Resume an interrupted HITL approval workflow")
    p_res.add_argument("--thread-id", required=True)
    p_res.add_argument("--action", choices=["approve", "edit_title", "reject"], default="approve")
    p_res.add_argument("--title", default="", help="Custom title when --action edit_title")
    p_res.add_argument("--mock", action="store_true")
    p_res.add_argument(
        "--scenario",
        choices=[
            "happy_path",
            "hallucination_then_fix",
            "persistent_hallucination",
            "evidence_gap_then_enrich",
        ],
        default="hallucination_then_fix",
    )

    p_tr = sub.add_parser("trace-report", help="Summarize token/cost/latency from trace.jsonl")
    p_tr.add_argument("trace_file", help="Path to runs/<thread_id>/trace.jsonl")

    p_idx = sub.add_parser("kb-index", help="Build or incrementally update the SQLite KB index")
    p_idx.add_argument("--cards-dir", required=True, help="Directory of Markdown knowledge cards")
    p_idx.add_argument("--db", default="", help="SQLite index path (defaults to RADAR_KB_DB)")
    p_idx.add_argument("--force", action="store_true", help="Re-index all files ignoring content hash")

    p_qs = sub.add_parser("kb-search", help="Search the knowledge base with hybrid/lexical RAG")
    p_qs.add_argument("query", help="Search query")
    p_qs.add_argument("--db", default="", help="SQLite index path (defaults to RADAR_KB_DB)")
    p_qs.add_argument("--mode", choices=["hybrid", "lexical"], default="hybrid")
    p_qs.add_argument("--limit", type=int, default=5)
    p_qs.add_argument("--min-actionability", type=int, default=3)
    p_qs.add_argument("--rerank", action="store_true")
    p_qs.add_argument("--mock", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return asyncio.run(_cmd_run(args))
    if args.command == "resume":
        return asyncio.run(_cmd_resume(args))
    if args.command == "trace-report":
        return _cmd_trace_report(args)
    if args.command == "kb-index":
        return asyncio.run(_cmd_kb_index(args))
    if args.command == "kb-search":
        return asyncio.run(_cmd_kb_search(args))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
