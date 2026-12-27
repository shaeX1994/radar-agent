"""Resilient parsing utilities for LLM outputs (loose JSON & YAML front matter)."""

from __future__ import annotations

import json
import re
from typing import Any

import yaml


def parse_json_loose(raw: str) -> Any:
    """Parse JSON robustly: strip code fences, surrounding prose, and raw control chars."""
    if not isinstance(raw, str):
        raise TypeError("Expected string JSON content")
    text = raw.strip().lstrip("\ufeff").strip()
    text = re.sub(r"^\s*```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError as first_err:
        err = first_err

    start = -1
    for i, ch in enumerate(text):
        if ch in "{[":
            start = i
            break
    if start < 0:
        raise ValueError(f"No JSON object or array found in response: {err}") from err

    open_ch = text[start]
    close_ch = "}" if open_ch == "{" else "]"
    out: list[str] = []
    depth = 0
    in_str = False
    esc = False
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if in_str:
            if esc:
                out.append(ch)
                esc = False
            elif ch == "\\":
                out.append(ch)
                esc = True
            elif ch == '"':
                out.append(ch)
                in_str = False
            elif ch == "\r":
                if i + 1 < n and text[i + 1] == "\n":
                    i += 1
                out.append("\\n")
            elif ch == "\n":
                out.append("\\n")
            elif ch == "\t":
                out.append("\\t")
            elif ord(ch) < 0x20:
                out.append(f"\\u{ord(ch):04x}")
            else:
                out.append(ch)
        else:
            if ch == '"':
                out.append(ch)
                in_str = True
            else:
                if ch == open_ch:
                    depth += 1
                elif ch == close_ch:
                    depth -= 1
                out.append(ch)
                if depth == 0:
                    break
        i += 1

    candidate = "".join(out)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        cleaned = re.sub(r",\s*([}\]])", r"\1", candidate)
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError as second_err:
            raise ValueError(f"Failed to parse JSON response: {second_err}") from second_err


def parse_frontmatter_markdown(raw: str) -> tuple[dict[str, Any], str]:
    """Extract optional YAML front matter and Markdown body from LLM output.

    Using YAML front matter instead of wrapping long Markdown inside JSON
    eliminates quote/newline escaping failures in production writing loops.
    """
    text = raw.strip().lstrip("\ufeff")
    text = re.sub(r"^\s*```(?:markdown|md)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text).strip()

    match = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n?(.*)$", text, flags=re.DOTALL)
    if not match:
        return {}, text

    fm_raw, body = match.group(1), match.group(2).strip()
    parsed = yaml.safe_load(fm_raw)
    meta = parsed if isinstance(parsed, dict) else {}
    return meta, body
