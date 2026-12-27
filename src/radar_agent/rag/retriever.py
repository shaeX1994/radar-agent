"""Cross-lingual Hybrid RAG Retriever: FTS5 + Vector RRF + Temporal Decay + Optional LLM Rerank."""

from __future__ import annotations

import math
import operator
import re
import sqlite3
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from radar_agent.core.json_utils import parse_json_loose
from radar_agent.core.llm import AsyncLLMClient
from radar_agent.rag.indexer import EmbedderFn, unpack_vector
from radar_agent.rag.models import SearchHit, SearchResponse

RRF_K = 60

# (half_life_days, decay_floor)
DECAY_PARAMS: dict[str, tuple[float, float]] = {
    "evergreen": (1460.0, 0.90),
    "mixed": (365.0, 0.50),
    "ephemeral": (120.0, 0.15),
}

STATUS_MULTIPLIERS: dict[str, float] = {
    "active": 1.00,
    "refined": 0.85,
    "superseded": 0.25,
}

ZH_STOPWORDS = frozenset(
    {
        "如何", "怎么", "怎样", "什么", "时候", "应该", "可以", "能否", "为什么", "哪些",
        "进行", "使用", "一个", "我们", "他们", "或者", "以及", "并且", "如果", "是否",
        "通过", "关于", "对于", "基于", "之间", "里面", "其中", "同时", "前提", "降低",
        "保证", "效果", "显著", "设计", "构建", "避免", "怎么选",
    }
)

# Bilingual technical synonym bridges for pure-lexical / offline fallback
OFFLINE_SYNONYMS: list[tuple[tuple[str, ...], list[str]]] = [
    (
        ("长时间", "长程", "长时", "持久", "长时间任务"),
        ["Harness", "managed", "session", "沙箱", "解耦", "异常恢复", "durable", "background"],
    ),
    (
        ("多 agent", "多agent", "子 agent", "子agent", "单 agent", "主循环"),
        ["Subagent", "Agent", "Loop", "折回", "折叠", "multi-agent", "subagents"],
    ),
    (
        ("上下文腐烂", "context rot", "窗口溢出", "上下文压缩", "上下文"),
        ["Context", "Engineering", "compaction", "渐进式披露", "context", "editing"],
    ),
    (
        ("工具接口", "工具描述", "mcp", "function calling", "调用错误"),
        ["writing-effective-tools", "Function", "Calling", "MCP", "工具", "tools", "tool"],
    ),
    (
        ("评测", "eval", "作弊", "过拟合", "benchmark"),
        ["Evals", "eval", "评测觉察", "judge", "benchmark", "browsecomp"],
    ),
    (
        ("权限隔离", "提示词注入", "凭证", "沙箱", "审批", "护栏"),
        ["Guardrails", "沙箱", "凭证", "auto-mode", "classifier", "sandbox", "permission", "codex"],
    ),
    (
        ("长期记忆", "跨会话", "记忆"),
        ["memory", "components", "dreaming", "预加载", "写入", "整理"],
    ),
    (
        ("token 成本", "token成本", "降本", "首字延迟", "ttft", "缓存"),
        ["TTFT", "caching", "token", "延迟", "成本", "decision", "a2ui", "context-editing"],
    ),
]


def compute_temporal_factor(
    published: str,
    volatility: str = "mixed",
    today: date | None = None,
) -> float:
    """Exponential decay with a volatility-aware floor so evergreen engineering guides stay relevant."""
    if not published or published.lower() == "undated":
        return 1.0
    m = re.search(r"(\d{4}-\d{2}-\d{2})", published)
    if not m:
        return 1.0
    try:
        pub_date = datetime.strptime(m.group(1), "%Y-%m-%d").date()
    except ValueError:
        return 1.0
    ref_day = today or datetime.now(UTC).date()
    age_days = max(0, (ref_day - pub_date).days)
    half_life, floor = DECAY_PARAMS.get(volatility, DECAY_PARAMS["mixed"])
    decayed = math.pow(0.5, age_days / half_life)
    return round(floor + (1.0 - floor) * decayed, 4)


def cosine_similarity(a: list[float], b: Any) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = float(sum(map(operator.mul, a, b)))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def expand_query_tokens(query: str) -> list[str]:
    """Expand query with bilingual technical bridge terms while removing single-char CJK noise."""
    q_low = query.lower()
    expanded = [query]
    for triggers, additions in OFFLINE_SYNONYMS:
        if any(t in q_low for t in triggers):
            expanded.extend(additions)

    # Extract ASCII terms and CJK bigrams only (no single-character CJK unigrams in query)
    joined = " ".join(expanded)
    raw_toks: list[str] = re.findall(r"[a-z0-9][a-z0-9_\-\.]*", joined.lower())
    for run in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]+", joined):
        if len(run) >= 2:
            for i in range(len(run) - 1):
                bg = run[i : i + 2]
                if bg not in ZH_STOPWORDS:
                    raw_toks.append(bg)

    seen: set[str] = set()
    unique: list[str] = []
    for tok in raw_toks:
        if len(tok) < 2 or tok in ZH_STOPWORDS:
            continue
        if tok not in seen:
            seen.add(tok)
            unique.append(tok)
    return unique[:36]


class HybridKBRetriever:
    """Hybrid FTS5 + dense vector retriever with RRF, temporal decay, and graceful offline fallback."""

    def __init__(
        self,
        db_path: Path,
        *,
        embedder: EmbedderFn | None = None,
        llm_client: AsyncLLMClient | None = None,
    ) -> None:
        self.db_path = db_path
        self.embedder = embedder
        self.llm_client = llm_client

    def _connect(self) -> sqlite3.Connection:
        if not self.db_path.is_file():
            raise FileNotFoundError(f"KB index database not found: {self.db_path}")
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    async def search(
        self,
        query: str,
        *,
        limit: int = 5,
        mode: Literal["hybrid", "lexical"] = "hybrid",
        min_actionability: int = 3,
        rerank: bool = False,
        today: date | None = None,
    ) -> SearchResponse:
        t0 = time.perf_counter()
        effective_mode: Literal["hybrid", "lexical"] = mode

        with self._connect() as conn:
            docs_by_id = self._load_eligible_docs(conn, min_actionability=min_actionability)
            if not docs_by_id:
                return SearchResponse(
                    query=query,
                    requested_mode=mode,
                    effective_mode="lexical",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                )

            lex_ranks = self._lexical_search(conn, query, eligible_ids=set(docs_by_id.keys()))
            vec_ranks: dict[str, int] = {}

            if mode == "hybrid" and self.embedder is not None:
                try:
                    q_vec = await self.embedder(query)
                    if q_vec:
                        vec_ranks = self._vector_search(docs_by_id, q_vec)
                    else:
                        effective_mode = "lexical"
                except (RuntimeError, ValueError, OSError):
                    # Graceful degradation: never fail retrieval when embedding API is down
                    effective_mode = "lexical"
            else:
                effective_mode = "lexical"

            candidate_ids = set(lex_ranks.keys()) | set(vec_ranks.keys())
            scored: list[SearchHit] = []
            for doc_id in candidate_ids:
                row = docs_by_id[doc_id]
                rrf_score = 0.0
                l_rank = lex_ranks.get(doc_id)
                v_rank = vec_ranks.get(doc_id)
                if l_rank is not None:
                    rrf_score += 1.0 / (RRF_K + l_rank)
                if v_rank is not None:
                    rrf_score += 1.0 / (RRF_K + v_rank)

                t_factor = compute_temporal_factor(
                    row["published"],
                    row["volatility"],
                    today=today,
                )
                s_mult = STATUS_MULTIPLIERS.get(row["status"], 1.0)
                final_score = round(rrf_score * t_factor * s_mult, 6)

                scored.append(
                    SearchHit(
                        doc_id=doc_id,
                        path=row["path"],
                        url=row["url"],
                        title=row["title"],
                        title_orig=row["title_orig"],
                        published=row["published"],
                        doc_type=row["doc_type"],
                        volatility=row["volatility"],
                        actionability=int(row["actionability"]),
                        score=final_score,
                        lexical_rank=l_rank,
                        vector_rank=v_rank,
                        temporal_factor=t_factor,
                        patterns=row["patterns"],
                        core_claims=row["core_claims"],
                        conditions=row["conditions"],
                        boundaries=row["boundaries"],
                        snippet=(row["core_claims"] or row["body"])[:240],
                    )
                )

        scored.sort(key=lambda h: h.score, reverse=True)
        pool = scored[: max(limit * 2, 10)]
        did_rerank = False

        if rerank and self.llm_client is not None and len(pool) > 1:
            reranked_pool = await self._listwise_rerank(query, pool)
            if reranked_pool is not None:
                pool = reranked_pool
                did_rerank = True

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return SearchResponse(
            query=query,
            requested_mode=mode,
            effective_mode=effective_mode,
            reranked=did_rerank,
            latency_ms=elapsed_ms,
            total_candidates=len(scored),
            results=pool[:limit],
        )

    def _load_eligible_docs(
        self,
        conn: sqlite3.Connection,
        *,
        min_actionability: int,
    ) -> dict[str, sqlite3.Row]:
        rows = conn.execute(
            """
            SELECT * FROM kb_docs
            WHERE actionability >= ?
              AND NOT (doc_type = 'release_announcement' AND actionability < 4)
            """,
            (min_actionability,),
        ).fetchall()
        return {row["doc_id"]: row for row in rows}

    def _lexical_search(
        self,
        conn: sqlite3.Connection,
        query: str,
        *,
        eligible_ids: set[str],
    ) -> dict[str, int]:
        tokens = expand_query_tokens(query)
        if not tokens:
            return {}
        fts_expr = " OR ".join(f'"{t.replace(chr(34), "")}"' for t in tokens)
        rows = conn.execute(
            """
            SELECT doc_id, bm25(kb_fts, 6.0, 4.0, 1.0) AS rank_score
            FROM kb_fts
            WHERE kb_fts MATCH ?
            ORDER BY rank_score ASC
            LIMIT 40
            """,
            (fts_expr,),
        ).fetchall()
        ranks: dict[str, int] = {}
        pos = 1
        for row in rows:
            did = row["doc_id"]
            if did in eligible_ids:
                ranks[did] = pos
                pos += 1
        return ranks

    def _vector_search(
        self,
        docs_by_id: dict[str, sqlite3.Row],
        query_vec: list[float],
    ) -> dict[str, int]:
        sims: list[tuple[str, float]] = []
        for doc_id, row in docs_by_id.items():
            blob = row["embedding"]
            if not blob:
                continue
            doc_vec = unpack_vector(blob)
            sim = cosine_similarity(query_vec, doc_vec)
            if sim > 0.0:
                sims.append((doc_id, sim))
        sims.sort(key=lambda item: item[1], reverse=True)
        return {doc_id: idx + 1 for idx, (doc_id, _) in enumerate(sims[:40])}

    async def _listwise_rerank(
        self,
        query: str,
        candidates: list[SearchHit],
    ) -> list[SearchHit] | None:
        items_text = "\n".join(
            f"{idx + 1}. [{h.doc_id}] {h.title} | 要点: {h.snippet[:140]}"
            for idx, h in enumerate(candidates)
        )
        prompt = (
            f"请按与问题的工程相关性与可执行度，对以下候选知识卡重新排序。\n"
            f"问题：{query}\n\n候选列表：\n{items_text}\n\n"
            '仅输出 JSON：{"order": ["doc_id_1", "doc_id_2", ...]}'
        )
        try:
            resp = await self.llm_client.complete(prompt, node="rag_rerank", tier="fast")  # type: ignore[union-attr]
            parsed = parse_json_loose(resp.content)
            order = parsed.get("order", [])
            if not isinstance(order, list) or not order:
                return None
            by_id = {h.doc_id: h for h in candidates}
            reordered: list[SearchHit] = []
            seen: set[str] = set()
            for did in order:
                s_did = str(did)
                if s_did in by_id and s_did not in seen:
                    reordered.append(by_id[s_did])
                    seen.add(s_did)
            for h in candidates:
                if h.doc_id not in seen:
                    reordered.append(h)
            return reordered
        except (RuntimeError, ValueError, TypeError, KeyError):
            return None
