"""Async web fetcher with retry/backoff and structure-preserving HTML -> Markdown cleaner."""

from __future__ import annotations

import asyncio
import html
import re
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field

_STRIP_TAGS = frozenset(
    {"script", "style", "noscript", "svg", "nav", "footer", "aside", "form", "iframe", "head"}
)
_DATE_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")


class WebFetchInput(BaseModel):
    url: str
    timeout_s: float = Field(default=30.0, gt=0)
    max_chars: int = Field(default=24000, ge=500)


class WebFetchResult(BaseModel):
    url: str
    domain: str
    title: str
    published: str = ""
    markdown: str
    char_count: int
    ok: bool = True
    error: str = ""


class _MarkdownHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._in_pre = False
        self._chunks: list[str] = []
        self.title: str = ""
        self.published: str = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "meta" and not self.published:
            name = (attr_map.get("property") or attr_map.get("name") or "").lower()
            if name in ("article:published_time", "pubdate", "publishdate", "date"):
                m = _DATE_RE.search(attr_map.get("content", ""))
                if m:
                    self.published = m.group(1)
        if t == "time" and not self.published:
            m = _DATE_RE.search(attr_map.get("datetime", ""))
            if m:
                self.published = m.group(1)
        if t == "title":
            self._in_title = True
            return
        if t in _STRIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if t in ("h1", "h2", "h3", "h4"):
            level = int(t[1])
            self._chunks.append(f"\n\n{'#' * level} ")
        elif t == "p":
            self._chunks.append("\n\n")
        elif t == "br":
            self._chunks.append("\n")
        elif t == "li":
            self._chunks.append("\n- ")
        elif t == "pre":
            self._in_pre = True
            self._chunks.append("\n\n```\n")
        elif t == "code" and not self._in_pre:
            self._chunks.append("`")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
            return
        if t in _STRIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return
        if t in ("h1", "h2", "h3", "h4", "p"):
            self._chunks.append("\n")
        elif t == "pre":
            self._in_pre = False
            self._chunks.append("\n```\n\n")
        elif t == "code" and not self._in_pre:
            self._chunks.append("`")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data.strip()
            return
        if self._skip_depth > 0:
            return
        if self._in_pre:
            self._chunks.append(data)
        else:
            collapsed = re.sub(r"[ \t\r\n]+", " ", data)
            if collapsed.strip():
                self._chunks.append(collapsed)

    def get_markdown(self) -> str:
        raw = html.unescape("".join(self._chunks))
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def html_to_clean_markdown(raw_html: str) -> tuple[str, str, str]:
    """Convert raw HTML into (title, published_date, clean_markdown)."""
    parser = _MarkdownHTMLParser()
    parser.feed(raw_html)
    parser.close()
    md = parser.get_markdown()
    published = parser.published
    if not published:
        m = _DATE_RE.search(raw_html[:8000])
        if m:
            published = m.group(1)
    return parser.title.strip(), published, md


class AsyncWebFetcher:
    """Async HTTP fetcher with retry/backoff and boilerplate stripping."""

    def __init__(self, max_retries: int = 3) -> None:
        self.max_retries = max_retries

    async def fetch(
        self,
        req: WebFetchInput,
        *,
        html_override: str | None = None,
    ) -> WebFetchResult:
        domain = urlparse(req.url).netloc.lower()
        if html_override is not None:
            title, published, md = html_to_clean_markdown(html_override)
            trimmed = md[: req.max_chars]
            return WebFetchResult(
                url=req.url,
                domain=domain,
                title=title or domain,
                published=published,
                markdown=trimmed,
                char_count=len(trimmed),
                ok=bool(trimmed),
            )

        headers = {
            "User-Agent": "radar-agent/0.1 (+https://github.com/shaeX1994/radar-agent)",
            "Accept": "text/html,application/xhtml+xml,text/markdown;q=0.9,*/*;q=0.8",
        }
        last_err = ""
        async with httpx.AsyncClient(
            timeout=req.timeout_s,
            follow_redirects=True,
            headers=headers,
        ) as client:
            for attempt in range(self.max_retries):
                try:
                    resp = await client.get(req.url)
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries - 1:
                        await asyncio.sleep(1.5 * (attempt + 1))
                        continue
                    resp.raise_for_status()
                    content_type = resp.headers.get("content-type", "").lower()
                    if "text/markdown" in content_type or "text/plain" in content_type:
                        md = resp.text.strip()[: req.max_chars]
                        return WebFetchResult(
                            url=req.url,
                            domain=domain,
                            title=domain,
                            markdown=md,
                            char_count=len(md),
                            ok=bool(md),
                        )
                    title, published, md = html_to_clean_markdown(resp.text)
                    trimmed = md[: req.max_chars]
                    return WebFetchResult(
                        url=req.url,
                        domain=domain,
                        title=title or domain,
                        published=published,
                        markdown=trimmed,
                        char_count=len(trimmed),
                        ok=bool(trimmed),
                    )
                except (httpx.HTTPError, OSError, ValueError) as exc:
                    last_err = str(exc)
                    if attempt < self.max_retries - 1:
                        await asyncio.sleep(1.5 * (attempt + 1))
                        continue

        return WebFetchResult(
            url=req.url,
            domain=domain,
            title=domain,
            markdown="",
            char_count=0,
            ok=False,
            error=last_err or "Unknown fetch error",
        )
