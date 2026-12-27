"""L1 RAG Golden-Set Evaluation runner (Hit@K, P50/P95 latency, noise & completeness gates).

Usage:
    python evals/run_kb_eval.py --cards-dir ../knowledge/cards --mode lexical --out runs/kb-eval.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from pathlib import Path
from typing import Any

from radar_agent.rag.indexer import HybridKBIndexer
from radar_agent.rag.retriever import HybridKBRetriever


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = math.ceil((pct / 100.0) * len(ordered)) - 1
    idx = max(0, min(len(ordered) - 1, idx))
    return round(float(ordered[idx]), 2)


def matches_patterns(item: dict[str, Any], patterns: list[str]) -> bool:
    haystack = " ".join(
        str(item.get(k, "") or "") for k in ("doc_id", "path", "url", "title", "title_orig")
    ).lower()
    return any(p and p.lower() in haystack for p in patterns)


def is_result_complete(item: dict[str, Any]) -> bool:
    has_action = bool(str(item.get("patterns", "")).strip() or str(item.get("core_claims", "")).strip())
    has_boundary = bool(
        str(item.get("conditions", "")).strip()
        or str(item.get("boundaries", "")).strip()
        or str(item.get("core_claims", "")).strip()
    )
    has_anchor = bool(str(item.get("url", "")).strip() or str(item.get("path", "")).strip())
    return has_action and has_boundary and has_anchor


async def evaluate_kb(
    *,
    queries_path: Path,
    cards_dir: Path,
    db_path: Path,
    mode: str = "lexical",
    limit: int = 5,
    min_actionability: int = 3,
) -> dict[str, Any]:
    suite = json.loads(queries_path.read_text(encoding="utf-8"))
    indexer = HybridKBIndexer(db_path)
    index_stats = await indexer.index_directory(cards_dir)
    retriever = HybridKBRetriever(db_path)

    latencies: list[float] = []
    records: list[dict[str, Any]] = []
    total_slots = 0
    low_act_slots = 0
    release_noise_slots = 0
    complete_slots = 0
    hit_count = 0
    q1_passed = False

    for q in suite["queries"]:
        resp = await retriever.search(
            q["query"],
            limit=limit,
            mode=mode,  # type: ignore[arg-type]
            min_actionability=min_actionability,
        )
        latencies.append(resp.latency_ms)
        top_k = int(q.get("top_k_target", 3))
        expected = list(q.get("expected_patterns", []))
        must_patterns = list(q.get("must_hit_patterns", []))
        must_top_k = int(q.get("must_hit_top_k", 3))

        hit_rank = 0
        must_rank = 0
        for idx, hit in enumerate(resp.results, start=1):
            item = hit.model_dump()
            total_slots += 1
            if hit.actionability < 3:
                low_act_slots += 1
            if hit.doc_type == "release_announcement" and hit.actionability < 4:
                release_noise_slots += 1
            if is_result_complete(item):
                complete_slots += 1
            if hit_rank == 0 and matches_patterns(item, expected):
                hit_rank = idx
            if must_patterns and must_rank == 0 and matches_patterns(item, must_patterns):
                must_rank = idx

        must_ok = (not must_patterns) or (0 < must_rank <= must_top_k)
        passed = (0 < hit_rank <= top_k) and must_ok
        if passed:
            hit_count += 1
        if q["id"] == "Q01":
            q1_passed = passed

        records.append(
            {
                "id": q["id"],
                "category": q.get("category", ""),
                "query": q["query"],
                "top_k_target": top_k,
                "hit_rank": hit_rank,
                "must_rank": must_rank,
                "passed": passed,
                "latency_ms": resp.latency_ms,
                "top1_doc_id": resp.results[0].doc_id if resp.results else "",
            }
        )

    total_q = len(records)
    hit_rate = round(hit_count / total_q, 4) if total_q else 0.0
    low_act_rate = round(low_act_slots / total_slots, 4) if total_slots else 0.0
    noise_rate = round(release_noise_slots / total_slots, 4) if total_slots else 0.0
    completeness_rate = round(complete_slots / total_slots, 4) if total_slots else 0.0
    p50 = percentile(latencies, 50)
    p95 = percentile(latencies, 95)

    gates_cfg = suite.get("pass_gates", {})
    max_p95 = float(
        gates_cfg.get("max_lexical_p95_ms", 1500.0)
        if mode == "lexical"
        else gates_cfg.get("max_hybrid_p95_ms", 12000.0)
    )
    gates = {
        "hit_rate_ok": hit_rate >= float(gates_cfg.get("min_top3_hit_rate", 0.90)),
        "q1_ok": q1_passed,
        "low_actionability_ok": low_act_rate <= float(gates_cfg.get("max_low_actionability_rate", 0.0)),
        "release_noise_ok": noise_rate <= float(gates_cfg.get("max_release_announcement_rate", 0.05)),
        "completeness_ok": completeness_rate >= float(gates_cfg.get("min_completeness_rate", 1.0)),
        "p95_latency_ok": p95 <= max_p95,
    }
    all_passed = all(gates.values())

    return {
        "suite": "L1_RAG_GOLDEN_SET",
        "mode": mode,
        "index_stats": index_stats,
        "metrics": {
            "total_queries": total_q,
            "passed_queries": hit_count,
            "top_k_hit_rate": hit_rate,
            "q1_passed": q1_passed,
            "low_actionability_leak_rate": low_act_rate,
            "release_noise_rate": noise_rate,
            "completeness_rate": completeness_rate,
            "p50_latency_ms": p50,
            "p95_latency_ms": p95,
        },
        "gates": gates,
        "all_gates_passed": all_passed,
        "records": records,
    }


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                continue

    parser = argparse.ArgumentParser(description="Run L1 RAG golden-set evaluation")
    parser.add_argument(
        "--queries",
        default="evals/datasets/kb_golden_queries.json",
    )
    parser.add_argument("--cards-dir", required=True)
    parser.add_argument("--db", default="runs/eval-kb.sqlite")
    parser.add_argument("--mode", choices=["lexical", "hybrid"], default="lexical")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--out", default="")
    parser.add_argument("--fail-on-gate", action="store_true")
    args = parser.parse_args(argv)

    result = asyncio.run(
        evaluate_kb(
            queries_path=Path(args.queries),
            cards_dir=Path(args.cards_dir),
            db_path=Path(args.db),
            mode=args.mode,
            limit=args.limit,
        )
    )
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
