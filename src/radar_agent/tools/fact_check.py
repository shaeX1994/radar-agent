"""Semantic fact-check tool verifying draft claims and boundaries strictly against evidence_md."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from radar_agent.core.json_utils import parse_json_loose
from radar_agent.core.llm import AsyncLLMClient
from radar_agent.core.skills import SkillLoader


class FactCheckInput(BaseModel):
    draft_md: str
    evidence_md: str


class FactCheckResult(BaseModel):
    passed: bool
    failure_type: Literal["none", "writing_issue", "evidence_gap"] = "none"
    issues: list[str] = Field(default_factory=list)
    missing_evidence_queries: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    raw_error: str = ""


class FactChecker:
    """Runs strong-tier LLM semantic faithfulness verification with fail-closed root-cause routing."""

    def __init__(self, llm: AsyncLLMClient, skills: SkillLoader) -> None:
        self.llm = llm
        self.skills = skills

    async def check(self, payload: FactCheckInput) -> FactCheckResult:
        try:
            rubric = self.skills.load_prompt("fact-check")
        except FileNotFoundError:
            rubric = "核对成稿是否忠实于证据包、是否夸大结论或遗漏适用边界。"

        prompt = (
            f"{rubric[:1600]}\n\n"
            "请严格输出 JSON，若不通过需区分根因 failure_type：\n"
            '- "writing_issue": 写作夸大/遗漏已有证据（应打回重写）\n'
            '- "evidence_gap": 上游证据包本身缺少关键数据或适用边界（应回流证据节点补全）\n'
            'JSON 格式：{"passed": true/false, "failure_type": "none|writing_issue|evidence_gap", '
            '"issues": ["..."], "missing_evidence_queries": ["..."], "confidence": 0.0-1.0}\n\n'
            f"--- 证据包 ---\n{payload.evidence_md}\n\n"
            f"--- 成稿 ---\n{payload.draft_md}"
        )
        resp = await self.llm.complete(prompt, node="fact_check", tier="strong")
        try:
            data = parse_json_loose(resp.content)
            if not isinstance(data, dict):
                raise TypeError("Fact-check response must be a JSON object")
            passed = bool(data.get("passed", False))
            issues = [str(item) for item in data.get("issues", []) if str(item).strip()]
            missing_queries = [
                str(q).strip()
                for q in data.get("missing_evidence_queries", [])
                if str(q).strip()
            ]
            raw_ft = str(data.get("failure_type", "none" if passed else "writing_issue")).strip()
            if passed:
                failure_type: Literal["none", "writing_issue", "evidence_gap"] = "none"
            elif raw_ft == "evidence_gap":
                failure_type = "evidence_gap"
            else:
                failure_type = "writing_issue"
            raw_conf = data.get("confidence", 0.9 if passed else 0.3)
            confidence = max(0.0, min(1.0, float(raw_conf)))
            return FactCheckResult(
                passed=passed,
                failure_type=failure_type,
                issues=issues,
                missing_evidence_queries=missing_queries,
                confidence=confidence,
            )
        except (ValueError, TypeError, KeyError) as exc:
            # Fail-closed: never silently pass when fact-check JSON is malformed
            return FactCheckResult(
                passed=False,
                failure_type="writing_issue",
                issues=[f"事实核验返回结构异常，为防止漏放幻觉已拦截：{exc}"],
                confidence=0.0,
                raw_error=str(exc),
            )
