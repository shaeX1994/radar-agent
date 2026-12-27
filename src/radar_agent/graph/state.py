"""Typed state schema for the LangGraph editorial & research StateGraph."""

from __future__ import annotations

from typing import Any, Literal, TypedDict


class RadarState(TypedDict, total=False):
    # Identity & routing
    thread_id: str
    trace_id: str
    kind: Literal["url", "topic", "daily", "article"]
    input_value: str
    direction: str
    status: Literal[
        "running",
        "awaiting_approval",
        "published",
        "rejected",
        "failsafe_stopped",
    ]

    # Evidence isolation
    evidence_md: str
    evidence_valid: bool
    no_go_reason: str

    # Topic & draft artifacts
    selected_topic: dict[str, Any]
    draft_md: str
    previous_draft_md: str
    summary: str

    # Review, Dual-Loop Reflection & Circuit Breakers
    guardrail_passed: bool
    guardrail_issues: list[dict[str, Any]]
    fact_check_passed: bool
    fact_check_issues: list[str]
    failure_type: Literal["none", "writing_issue", "evidence_gap"]
    missing_evidence_queries: list[str]
    retry_count: int
    max_retries: int
    evidence_retry_count: int
    max_evidence_retries: int
    write_attempts: int
    max_write_attempts: int

    # Titles & Human-in-the-Loop approval
    title_candidates: list[str]
    final_title: str
    approval_decision: Literal["approve", "edit_title", "reject"]

    # Output & observability
    published_files: dict[str, str]
    failsafe_reason: str
    cost_summary: dict[str, Any]
