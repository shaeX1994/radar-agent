"""LangGraph StateGraph assembly with Reflection loop, SqliteSaver checkpointing, and HITL."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph

from radar_agent.graph.nodes import GraphDeps, build_nodes
from radar_agent.graph.state import RadarState


def route_after_evidence(state: RadarState) -> str:
    if not state.get("evidence_valid", False):
        return "failsafe_node"
    if state.get("kind") == "daily":
        return "topic_node"
    return "write_node"


def route_after_review(state: RadarState) -> str:
    if state.get("guardrail_passed") and state.get("fact_check_passed"):
        return "title_node"

    # Global write circuit breaker: cap total write/revise executions across both loops
    write_attempts = int(state.get("write_attempts", 0))
    max_write_attempts = int(state.get("max_write_attempts", 4))
    if write_attempts >= max_write_attempts:
        return "failsafe_node"

    # Root-cause loop 1: evidence_gap backtracks to evidence_node to enrich evidence_md
    if state.get("failure_type") == "evidence_gap":
        ev_retries = int(state.get("evidence_retry_count", 0))
        max_ev_retries = int(state.get("max_evidence_retries", 1))
        if ev_retries < max_ev_retries:
            return "evidence_node"
        return "failsafe_node"

    # Root-cause loop 2: writing_issue / guardrail violation routes to revise_node
    retries = int(state.get("retry_count", 0))
    max_retries = int(state.get("max_retries", 2))
    if retries < max_retries:
        return "revise_node"
    return "failsafe_node"


def route_after_approval(state: RadarState) -> str:
    if state.get("approval_decision") == "reject":
        return END
    return "publish_node"


@asynccontextmanager
async def open_checkpointer(db_path: Path | None) -> AsyncIterator[Any]:
    """Open an AsyncSqliteSaver checkpointer (or MemorySaver when db_path is None)."""
    if db_path is None:
        yield MemorySaver()
        return
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as saver:
        yield saver


def build_radar_graph(deps: GraphDeps, checkpointer: Any | None = None) -> Any:
    """Compile the thin LangGraph StateGraph for radar-agent."""
    nodes = build_nodes(deps)
    builder = StateGraph(RadarState)

    for name, fn in nodes.items():
        builder.add_node(name, fn)

    builder.add_edge(START, "evidence_node")
    builder.add_conditional_edges(
        "evidence_node",
        route_after_evidence,
        {
            "topic_node": "topic_node",
            "write_node": "write_node",
            "failsafe_node": "failsafe_node",
        },
    )
    builder.add_edge("topic_node", "write_node")
    builder.add_edge("write_node", "review_node")
    builder.add_conditional_edges(
        "review_node",
        route_after_review,
        {
            "title_node": "title_node",
            "revise_node": "revise_node",
            "evidence_node": "evidence_node",
            "failsafe_node": "failsafe_node",
        },
    )
    builder.add_edge("revise_node", "review_node")
    builder.add_edge("title_node", "approval_node")
    builder.add_conditional_edges(
        "approval_node",
        route_after_approval,
        {
            "publish_node": "publish_node",
            END: END,
        },
    )
    builder.add_edge("publish_node", END)
    builder.add_edge("failsafe_node", END)

    return builder.compile(checkpointer=checkpointer)
