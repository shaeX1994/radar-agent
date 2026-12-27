"""Unit tests for Pydantic-validated tools: web_fetch, fact_check, and WeChat renderer."""

from __future__ import annotations

from pathlib import Path

import pytest

from radar_agent.config import RadarSettings
from radar_agent.core.llm import AsyncLLMClient
from radar_agent.core.skills import SkillLoader
from radar_agent.tools.fact_check import FactChecker, FactCheckInput
from radar_agent.tools.renderer import RenderInput, WeChatRenderer
from radar_agent.tools.web_fetch import AsyncWebFetcher, WebFetchInput


@pytest.mark.asyncio
async def test_web_fetcher_strips_boilerplate_and_extracts_metadata() -> None:
    sample_html = """
    <html>
      <head>
        <title>Building Effective Agents</title>
        <meta property="article:published_time" content="2026-12-15T10:00:00Z" />
        <style>.nav { display: none; }</style>
      </head>
      <body>
        <nav>Home | Pricing | Login</nav>
        <main>
          <h1>Building Effective Agents</h1>
          <p>Keep the agent loop slim and composable.</p>
          <pre><code>def loop(): pass</code></pre>
        </main>
        <footer>Copyright 2026</footer>
      </body>
    </html>
    """
    fetcher = AsyncWebFetcher()
    res = await fetcher.fetch(
        WebFetchInput(url="https://www.anthropic.com/engineering/building-effective-agents"),
        html_override=sample_html,
    )
    assert res.ok is True
    assert res.title == "Building Effective Agents"
    assert res.published == "2026-12-15"
    assert "Keep the agent loop slim" in res.markdown
    assert "Pricing" not in res.markdown
    assert "Copyright" not in res.markdown


@pytest.mark.asyncio
async def test_fact_checker_fails_closed_on_malformed_json(tmp_path: Path) -> None:
    settings = RadarSettings(mock_mode=True, runs_dir=tmp_path)
    llm = AsyncLLMClient(
        settings=settings,
        mock_responder=lambda node, prompt, model: "not valid json at all",
    )
    skills = SkillLoader(settings.skills_dir, settings.configs_dir / "prompts")
    checker = FactChecker(llm=llm, skills=skills)

    res = await checker.check(
        FactCheckInput(draft_md="# Demo\n内容", evidence_md="证据：延迟降低 20%")
    )
    assert res.passed is False
    assert res.confidence == 0.0
    assert res.raw_error


def test_wechat_renderer_produces_deterministic_classic_blue_html(tmp_path: Path) -> None:
    settings = RadarSettings()
    renderer = WeChatRenderer(settings.configs_dir / "wechat-style.json")
    article = (
        "# 长程 Agent 解耦\n\n"
        "## 核心机制\n\n"
        "把 ***大脑*** 和 **双手** 拆开后，调用 `resume()` 即可无损续跑。\n"
    )
    res = renderer.render(
        RenderInput(
            article_md=article,
            title="长程 Agent 解耦",
            summary="摘要内容",
            out_dir=tmp_path,
        )
    )
    html_out = Path(res.html_path).read_text(encoding="utf-8")
    assert Path(res.preview_path).is_file()
    assert "#0F4C81" in html_out
    assert "01 · 核心机制" in html_out
    assert "<code " in html_out
