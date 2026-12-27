"""SQLite FTS5 + optional dense vector indexer for Markdown knowledge cards."""

from __future__ import annotations

import array
import hashlib
import json
import re
import sqlite3
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import urlsplit

from radar_agent.core.json_utils import parse_frontmatter_markdown
from radar_agent.rag.models import KBCardDocument

TRACKING_QUERY_RE = re.compile(
    r"^(?:utm_.*|ref|referrer|source|spm|fbclid|gclid|mc_cid|mc_eid|_hsenc|_hsmi|generate-content|hl)$",
    re.IGNORECASE,
)
CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")

EmbedderFn = Callable[[str], Awaitable[list[float]]]


def normalize_url_key(url: str) -> str:
    """Normalize URL by stripping tracking params while keeping business query params."""
    if not url:
        return ""
    text = url.strip()
    try:
        parts = urlsplit(text)
        if not parts.scheme or not parts.netloc:
            raise ValueError("not a full url")
        kept: list[str] = []
        if parts.query:
            for pair in parts.query.split("&"):
                if not pair:
                    continue
                name = pair.split("=", 1)[0].lower()
                if TRACKING_QUERY_RE.match(name):
                    continue
                kept.append(pair)
        base = f"{parts.scheme}://{parts.netloc}{parts.path}".lower().rstrip("/")
        base = re.sub(r"\.md$", "", base)
        if kept:
            base += "?" + "&".join(kept).lower()
        return base
    except ValueError:
        k = re.split(r"[?#]", text.lower(), maxsplit=1)[0].rstrip("/")
        return re.sub(r"\.md$", "", k)


def pack_vector(vec: list[float]) -> bytes:
    arr = array.array("f", vec)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def unpack_vector(blob: bytes) -> array.array:
    arr = array.array("f")
    arr.frombytes(blob)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr


def tokenize_for_fts(text: str) -> str:
    """Space-separate CJK bigrams/unigrams alongside ASCII tokens for SQLite FTS5."""
    lowered = text.lower()
    # Keep ASCII words and also emit CJK bigrams so Chinese queries match reliably in FTS5
    tokens: list[str] = re.findall(r"[a-z0-9][a-z0-9_\-\.]*", lowered)
    cjk_runs = re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]+", text)
    for run in cjk_runs:
        if len(run) == 1:
            tokens.append(run)
        else:
            for i in range(len(run) - 1):
                tokens.append(run[i : i + 2])
            tokens.extend(run)
    return " ".join(tokens)


def _extract_section(body: str, heading_keywords: tuple[str, ...]) -> str:
    """Extract text under the first Markdown H2/H3 matching any keyword."""
    pattern = re.compile(r"(?m)^#{2,3}\s+(.+?)\s*$")
    matches = list(pattern.finditer(body))
    for idx, m in enumerate(matches):
        heading = m.group(1).strip().lower()
        if any(kw.lower() in heading for kw in heading_keywords):
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
            return body[start:end].strip()
    return ""


def parse_card_file(path: Path) -> KBCardDocument:
    """Parse a Markdown knowledge card file into a structured KBCardDocument."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_frontmatter_markdown(raw)

    title = str(meta.get("title", "")).strip()
    if not title:
        m = re.search(r"(?m)^#\s+(.+?)\s*$", body)
        title = m.group(1).strip() if m else path.stem

    url = str(meta.get("url") or meta.get("source_url") or "").strip()
    if not url:
        m_url = re.search(r"https?://[^\s\)\]>\"']+", raw)
        if m_url:
            url = m_url.group(0).rstrip(".,;:")

    tags_raw = meta.get("tags", [])
    if isinstance(tags_raw, str):
        tags = [t.strip() for t in re.split(r"[,，]", tags_raw) if t.strip()]
    elif isinstance(tags_raw, list):
        tags = [str(t).strip() for t in tags_raw if str(t).strip()]
    else:
        tags = []

    volatility = str(meta.get("volatility", "mixed")).strip().lower()
    if volatility not in ("evergreen", "mixed", "ephemeral"):
        volatility = "mixed"

    status = str(meta.get("status", "active")).strip().lower()
    if status not in ("active", "refined", "superseded"):
        status = "active"

    try:
        actionability = max(1, min(5, int(meta.get("actionability", 4))))
    except (TypeError, ValueError):
        actionability = 4

    published = str(meta.get("published") or meta.get("date") or "").strip()
    if not published:
        m_date = re.search(r"(20\d{2}-\d{2}-\d{2})", path.name)
        if m_date:
            published = m_date.group(1)

    patterns = str(meta.get("patterns", "")).strip() or _extract_section(
        body, ("模式", "做法", "方法", "可执行", "实践", "pattern", "action")
    )
    core_claims = str(meta.get("core_claims", "")).strip() or _extract_section(
        body, ("核心", "结论", "要点", "观点", "摘要", "claim", "summary")
    )
    conditions = str(meta.get("conditions", "")).strip() or _extract_section(
        body, ("条件", "前提", "适用", "condition")
    )
    boundaries = str(meta.get("boundaries", "")).strip() or _extract_section(
        body, ("边界", "局限", "失效", "风险", "反例", "boundary", "limit")
    )
    # Fallback so well-formed short cards still expose actionable content
    if not core_claims:
        core_claims = body[:400].strip()

    content_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return KBCardDocument(
        doc_id=str(meta.get("id") or path.stem),
        path=str(path),
        url=url,
        title=title,
        title_orig=str(meta.get("title_orig", "")).strip(),
        source_org=str(meta.get("org") or meta.get("source") or "").strip(),
        published=published,
        doc_type=str(meta.get("doc_type", "engineering_practice")).strip(),
        volatility=volatility,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        actionability=actionability,
        tags=tags,
        patterns=patterns,
        core_claims=core_claims,
        conditions=conditions,
        boundaries=boundaries,
        body=body,
        content_hash=content_hash,
    )


class HybridKBIndexer:
    """Idempotent SQLite FTS5 + dense vector indexer for knowledge cards."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kb_docs (
                    doc_id TEXT PRIMARY KEY,
                    path TEXT NOT NULL,
                    url TEXT NOT NULL,
                    url_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    title_orig TEXT NOT NULL,
                    source_org TEXT NOT NULL,
                    published TEXT NOT NULL,
                    doc_type TEXT NOT NULL,
                    volatility TEXT NOT NULL,
                    status TEXT NOT NULL,
                    actionability INTEGER NOT NULL,
                    tags_json TEXT NOT NULL,
                    patterns TEXT NOT NULL,
                    core_claims TEXT NOT NULL,
                    conditions TEXT NOT NULL,
                    boundaries TEXT NOT NULL,
                    body TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    embedding BLOB
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS kb_fts USING fts5(
                    doc_id UNINDEXED,
                    title_tok,
                    tags_tok,
                    body_tok
                );
                """
            )

    async def index_directory(
        self,
        cards_dir: Path,
        *,
        embedder: EmbedderFn | None = None,
        force: bool = False,
    ) -> dict[str, int]:
        """Index all Markdown files in cards_dir incrementally."""
        if not cards_dir.is_dir():
            raise FileNotFoundError(f"Cards directory not found: {cards_dir}")

        files = sorted(cards_dir.glob("*.md"))
        indexed = 0
        skipped = 0

        with self._connect() as conn:
            existing: dict[str, tuple[str, bool]] = {
                row["doc_id"]: (row["content_hash"], row["embedding"] is not None)
                for row in conn.execute("SELECT doc_id, content_hash, embedding FROM kb_docs")
            }

            for path in files:
                doc = parse_card_file(path)
                prev = existing.get(doc.doc_id)
                needs_embed = embedder is not None and (prev is None or not prev[1])
                if not force and prev is not None and prev[0] == doc.content_hash and not needs_embed:
                    skipped += 1
                    continue

                embedding_blob: bytes | None = None
                if embedder is not None:
                    embed_text = f"{doc.title}\n{' '.join(doc.tags)}\n{doc.core_claims}\n{doc.patterns}"
                    vec = await embedder(embed_text[:6000])
                    if vec:
                        embedding_blob = pack_vector(vec)

                self._upsert_doc(conn, doc, embedding_blob)
                indexed += 1

        return {"total_files": len(files), "indexed": indexed, "skipped": skipped}

    def _upsert_doc(
        self,
        conn: sqlite3.Connection,
        doc: KBCardDocument,
        embedding_blob: bytes | None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO kb_docs (
                doc_id, path, url, url_key, title, title_orig, source_org,
                published, doc_type, volatility, status, actionability,
                tags_json, patterns, core_claims, conditions, boundaries,
                body, content_hash, embedding
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                path=excluded.path,
                url=excluded.url,
                url_key=excluded.url_key,
                title=excluded.title,
                title_orig=excluded.title_orig,
                source_org=excluded.source_org,
                published=excluded.published,
                doc_type=excluded.doc_type,
                volatility=excluded.volatility,
                status=excluded.status,
                actionability=excluded.actionability,
                tags_json=excluded.tags_json,
                patterns=excluded.patterns,
                core_claims=excluded.core_claims,
                conditions=excluded.conditions,
                boundaries=excluded.boundaries,
                body=excluded.body,
                content_hash=excluded.content_hash,
                embedding=COALESCE(excluded.embedding, kb_docs.embedding)
            """,
            (
                doc.doc_id,
                doc.path,
                doc.url,
                normalize_url_key(doc.url),
                doc.title,
                doc.title_orig,
                doc.source_org,
                doc.published,
                doc.doc_type,
                doc.volatility,
                doc.status,
                doc.actionability,
                json.dumps(doc.tags, ensure_ascii=False),
                doc.patterns,
                doc.core_claims,
                doc.conditions,
                doc.boundaries,
                doc.body,
                doc.content_hash,
                embedding_blob,
            ),
        )
        conn.execute("DELETE FROM kb_fts WHERE doc_id = ?", (doc.doc_id,))
        conn.execute(
            "INSERT INTO kb_fts (doc_id, title_tok, tags_tok, body_tok) VALUES (?, ?, ?, ?)",
            (
                doc.doc_id,
                tokenize_for_fts(f"{doc.title} {doc.title_orig} {doc.doc_id}"),
                tokenize_for_fts(" ".join(doc.tags)),
                tokenize_for_fts(
                    f"{doc.patterns} {doc.core_claims} {doc.conditions} {doc.boundaries} {doc.body}"
                ),
            ),
        )
