"""Deterministic article guardrails: numeric hallucination check, formatting, and safe splitting."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

_DATE_RE = re.compile(r"\b20\d{2}[-/年]\d{1,2}(?:[-/月]\d{1,2}日?)?\b")
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])(\d+(?:\.\d+)?%?)")
_URL_RE = re.compile(r"https?://\S+")


class GuardrailIssue(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    message: str


class GuardrailReport(BaseModel):
    passed: bool
    issues: list[GuardrailIssue] = Field(default_factory=list)
    hallucinated_numbers: list[str] = Field(default_factory=list)

    def format_feedback(self) -> str:
        if not self.issues:
            return "All guardrails passed."
        lines = [f"- [{it.severity.upper()}:{it.code}] {it.message}" for it in self.issues]
        return "\n".join(lines)


def _strip_sources_section(article_md: str) -> str:
    """Exclude the trailing '## 来源' section from body checks."""
    parts = re.split(r"\r?\n##\s*来源\b", article_md, maxsplit=1)
    return parts[0]


def _extract_groundable_numbers(text: str) -> set[str]:
    """Extract quantitative numbers while ignoring calendar dates and Markdown heading indices."""
    cleaned = _DATE_RE.sub(" ", text)
    cleaned = re.sub(r"(?m)^#{1,6}\s+\d+[\.、]\s*", "", cleaned)
    cleaned = _URL_RE.sub(" ", cleaned)
    found: set[str] = set()
    for match in _NUMBER_RE.finditer(cleaned):
        tok = match.group(1)
        # Skip single-digit structural ordinals like "1" / "2" / "3"
        if tok.isdigit() and len(tok) == 1 and int(tok) <= 5:
            continue
        found.add(tok)
    return found


def check_numeric_grounding(article_md: str, evidence_md: str) -> list[str]:
    """Return numbers present in article body that do not appear in the evidence pack."""
    if not evidence_md.strip():
        return []
    body = _strip_sources_section(article_md)
    article_nums = _extract_groundable_numbers(body)
    evidence_nums = _extract_groundable_numbers(evidence_md)
    return sorted(n for n in article_nums if n not in evidence_nums)


def split_long_paragraphs(text: str, soft_limit: int = 100, hard_limit: int = 120) -> str:
    """Split overly long paragraphs at sentence/semicolon boundaries without breaking **bold** pairs."""
    paragraphs = re.split(r"\r?\n\s*\r?\n", text.strip())
    result: list[str] = []

    for para in paragraphs:
        stripped = para.strip()
        if not stripped or stripped.startswith("#") or len(stripped) <= hard_limit:
            result.append(stripped)
            continue

        # Prefer splitting at '。' or '；' near soft_limit while keeping ** pairs balanced
        best_idx = -1
        for m in re.finditer(r"[。；;]", stripped):
            idx = m.end()
            if idx < 25 or len(stripped) - idx < 20:
                continue
            left = stripped[:idx]
            if left.count("**") % 2 != 0:
                continue
            if abs(idx - soft_limit) <= 45:
                best_idx = idx
                break
            if best_idx == -1:
                best_idx = idx

        if best_idx > 0:
            left = stripped[:best_idx].strip()
            right = stripped[best_idx:].strip()
            if left.endswith(("；", ";")):
                left = left[:-1] + "。"
            result.append(left)
            result.append(right)
        else:
            result.append(stripped)

    return "\n\n".join(p for p in result if p)


def validate_article(
    article_md: str,
    summary: str,
    evidence_md: str = "",
    *,
    min_summary_len: int = 40,
    max_summary_len: int = 120,
    max_title_len: int = 32,
    max_body_chars: int = 3600,
) -> GuardrailReport:
    """Run deterministic, zero-cost production guardrails on a generated draft."""
    issues: list[GuardrailIssue] = []
    body = _strip_sources_section(article_md).strip()
    lines = body.splitlines()

    # 1. Title check
    title_line = next((ln.strip() for ln in lines if ln.strip().startswith("# ")), "")
    if not title_line:
        issues.append(
            GuardrailIssue(
                code="MISSING_TITLE",
                severity="error",
                message="缺少一级标题（# 标题）。",
            )
        )
    else:
        title_text = title_line[2:].strip()
        if len(title_text) > max_title_len:
            issues.append(
                GuardrailIssue(
                    code="TITLE_TOO_LONG",
                    severity="error",
                    message=f"标题过长（{len(title_text)} 字 > {max_title_len} 字）。",
                )
            )

    # 2. Summary length check
    s_len = len(summary.strip())
    if s_len < min_summary_len or s_len > max_summary_len:
        issues.append(
            GuardrailIssue(
                code="SUMMARY_LENGTH",
                severity="error",
                message=f"摘要字数需在 {min_summary_len}-{max_summary_len} 字之间，当前为 {s_len} 字。",
            )
        )

    # 3. Forbidden elements in WeChat body (blockquotes, Markdown tables, raw external URLs)
    if re.search(r"(?m)^\s*>\s+", body):
        issues.append(
            GuardrailIssue(
                code="FORBIDDEN_BLOCKQUOTE",
                severity="error",
                message="正文禁止使用引用块（>），请改为普通段落叙述。",
            )
        )
    if re.search(r"(?m)^\s*\|.+\|\s*$", body):
        issues.append(
            GuardrailIssue(
                code="FORBIDDEN_TABLE",
                severity="error",
                message="正文禁止直接使用 Markdown 表格，宽表需转图片或改为文字叙述。",
            )
        )
    if _URL_RE.search(body):
        issues.append(
            GuardrailIssue(
                code="FORBIDDEN_INLINE_URL",
                severity="error",
                message="正文禁止出现外链 URL，请统一放到文末「## 来源」。",
            )
        )

    # 4. Balanced bold markers
    for idx, para in enumerate(re.split(r"\r?\n\s*\r?\n", body), start=1):
        if para.count("**") % 2 != 0:
            issues.append(
                GuardrailIssue(
                    code="UNBALANCED_BOLD",
                    severity="error",
                    message=f"第 {idx} 段出现未成对的加粗标记（**）。",
                )
            )

    # 5. Body length ceiling
    if len(body) > max_body_chars:
        issues.append(
            GuardrailIssue(
                code="BODY_TOO_LONG",
                severity="error",
                message=f"正文总字数超限（{len(body)} > {max_body_chars}），请精简。",
            )
        )

    # 6. Numeric hallucination check against evidence pack
    hallucinated = check_numeric_grounding(article_md, evidence_md)
    if hallucinated:
        issues.append(
            GuardrailIssue(
                code="NUMERIC_HALLUCINATION",
                severity="error",
                message=f"正文出现证据包中未记载的数字：{', '.join(hallucinated)}。请删除或核对证据包。",
            )
        )

    has_error = any(it.severity == "error" for it in issues)
    return GuardrailReport(
        passed=not has_error,
        issues=issues,
        hallucinated_numbers=hallucinated,
    )
