"""Pydantic data models for the Hybrid Knowledge Base RAG engine."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class KBCardDocument(BaseModel):
    doc_id: str
    path: str
    url: str = ""
    title: str
    title_orig: str = ""
    source_org: str = ""
    published: str = ""
    doc_type: str = "engineering_practice"
    volatility: Literal["evergreen", "mixed", "ephemeral"] = "mixed"
    status: Literal["active", "refined", "superseded"] = "active"
    actionability: int = Field(default=4, ge=1, le=5)
    tags: list[str] = Field(default_factory=list)
    patterns: str = ""
    core_claims: str = ""
    conditions: str = ""
    boundaries: str = ""
    body: str = ""
    content_hash: str = ""


class SearchHit(BaseModel):
    doc_id: str
    path: str
    url: str
    title: str
    title_orig: str = ""
    published: str = ""
    doc_type: str = ""
    volatility: str = "mixed"
    actionability: int = 4
    score: float
    lexical_rank: int | None = None
    vector_rank: int | None = None
    temporal_factor: float = 1.0
    patterns: str = ""
    core_claims: str = ""
    conditions: str = ""
    boundaries: str = ""
    snippet: str = ""


class SearchResponse(BaseModel):
    query: str
    requested_mode: Literal["hybrid", "lexical"]
    effective_mode: Literal["hybrid", "lexical"]
    reranked: bool = False
    latency_ms: float = 0.0
    total_candidates: int = 0
    results: list[SearchHit] = Field(default_factory=list)
