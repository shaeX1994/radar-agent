"""Deterministic WeChat Classic-Blue HTML renderer driven by configs/wechat-style.json."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

_INLINE_RE = re.compile(r"(`[^`]+`)|(\*\*\*.+?\*\*\*)|(\*\*.+?\*\*)")


class RenderInput(BaseModel):
    article_md: str
    title: str
    summary: str
    out_dir: Path
    include_footer: bool = True


class RenderResult(BaseModel):
    html_path: str
    preview_path: str
    char_count: int


def _load_tokens(style_path: Path) -> dict[str, Any]:
    if not style_path.is_file():
        return {
            "primary": "#0F4C81",
            "text": "#222222",
            "muted": "#666666",
            "font": "Georgia, 'Songti SC', SimSun, serif",
            "size": 16,
            "lh": 1.75,
            "footer": "",
        }
    raw = json.loads(style_path.read_text(encoding="utf-8"))
    theme = raw.get("theme", {})
    colors = raw.get("colors", {})
    typo = raw.get("typography", {})
    footer_cfg = raw.get("footer", {})
    footer_text = footer_cfg.get("text", "") if isinstance(footer_cfg, dict) else str(footer_cfg)
    return {
        "primary": theme.get("primary", "#0F4C81"),
        "text": colors.get("text", "#222222"),
        "muted": colors.get("muted", "#666666"),
        "font": typo.get("fontStack", "Georgia, 'Songti SC', SimSun, serif"),
        "size": typo.get("size", 16),
        "lh": typo.get("lineHeight", 1.75),
        "footer": footer_text,
    }


def _render_inline(text: str, primary: str) -> str:
    def _sub(match: re.Match[str]) -> str:
        code, term, bold = match.group(1), match.group(2), match.group(3)
        if code:
            inner = html.escape(code[1:-1])
            return (
                '<code style="background:#F1F6FB;padding:2px 5px;border-radius:3px;'
                f'font-size:14px;color:{primary};">{inner}</code>'
            )
        if term:
            inner = html.escape(term[3:-3])
            return f'<strong style="color:{primary};font-weight:700;">{inner}</strong>'
        if bold:
            inner = html.escape(bold[2:-2])
            return f'<strong style="font-weight:700;">{inner}</strong>'
        return html.escape(match.group(0))

    parts: list[str] = []
    last = 0
    for m in _INLINE_RE.finditer(text):
        if m.start() > last:
            parts.append(html.escape(text[last : m.start()]))
        parts.append(_sub(m))
        last = m.end()
    if last < len(text):
        parts.append(html.escape(text[last:]))
    return "".join(parts)


class WeChatRenderer:
    """Renders Markdown articles into deterministic Classic-Blue WeChat HTML."""

    def __init__(self, style_path: Path) -> None:
        self.tokens = _load_tokens(style_path)

    def render(self, req: RenderInput) -> RenderResult:
        req.out_dir.mkdir(parents=True, exist_ok=True)
        primary = self.tokens["primary"]
        text_color = self.tokens["text"]
        muted = self.tokens["muted"]
        font = self.tokens["font"]
        size = self.tokens["size"]
        lh = self.tokens["lh"]

        blocks: list[str] = []
        section_num = 0
        for raw_block in re.split(r"\r?\n\s*\r?\n", req.article_md.strip()):
            block = raw_block.strip()
            if not block or block == "---":
                continue
            if block.startswith("# "):
                h1 = html.escape(block[2:].strip())
                blocks.append(
                    f'<h1 style="font-size:22px;line-height:1.4;color:{primary};'
                    f'margin:0 0 18px 0;font-weight:700;">{h1}</h1>'
                )
            elif block.startswith("## "):
                section_num += 1
                h2 = html.escape(block[3:].strip())
                blocks.append(
                    f'<h2 style="font-size:18px;line-height:1.45;color:{primary};'
                    f'border-left:4px solid {primary};padding-left:10px;margin:24px 0 12px 0;">'
                    f"{section_num:02d} · {h2}</h2>"
                )
            else:
                rendered = _render_inline(block.replace("\n", "<br/>"), primary)
                blocks.append(
                    f'<p style="font-size:{size}px;line-height:{lh};color:{text_color};'
                    f'margin:0 0 16px 0;text-align:justify;">{rendered}</p>'
                )

        if req.include_footer and self.tokens["footer"]:
            footer_html = html.escape(self.tokens["footer"])
            blocks.append(
                f'<hr style="border:none;border-top:1px solid #E2E8F0;margin:24px 0 14px 0;"/>'
                f'<p style="font-size:13px;line-height:1.6;color:{muted};margin:0;">{footer_html}</p>'
            )

        section_html = (
            f'<section style="max-width:677px;margin:0 auto;padding:8px 12px;'
            f'font-family:{font};">{"".join(blocks)}</section>'
        )

        html_path = req.out_dir / "wechat.html"
        preview_path = req.out_dir / "wechat-preview.html"
        html_path.write_text(section_html, encoding="utf-8")

        preview_doc = (
            "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'/>"
            f"<title>{html.escape(req.title)}</title></head>"
            f"<body style='background:#f8fafc;padding:24px;'>{section_html}</body></html>"
        )
        preview_path.write_text(preview_doc, encoding="utf-8")

        return RenderResult(
            html_path=str(html_path),
            preview_path=str(preview_path),
            char_count=len(req.article_md),
        )
