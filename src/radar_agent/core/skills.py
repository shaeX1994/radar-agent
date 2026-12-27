"""Loader for migrated Skills (skills/<name>/SKILL.md) and Prompts (configs/prompts/<name>.md)."""

from __future__ import annotations

from pathlib import Path


class SkillLoader:
    """Loads reusable SKILL.md instructions and prompt templates from radar-agent/."""

    def __init__(self, skills_dir: Path, prompts_dir: Path) -> None:
        self.skills_dir = skills_dir
        self.prompts_dir = prompts_dir
        self._cache: dict[Path, str] = {}

    def load_skill(self, skill_name: str) -> str:
        path = self.skills_dir / skill_name / "SKILL.md"
        if not path.is_file():
            raise FileNotFoundError(f"Skill not found: {path}")
        return self._read_cached(path)

    def load_prompt(self, prompt_name: str) -> str:
        filename = prompt_name if prompt_name.endswith(".md") else f"{prompt_name}.md"
        path = self.prompts_dir / filename
        if not path.is_file():
            raise FileNotFoundError(f"Prompt template not found: {path}")
        return self._read_cached(path)

    def list_skills(self) -> list[str]:
        if not self.skills_dir.is_dir():
            return []
        return sorted(
            p.name
            for p in self.skills_dir.iterdir()
            if p.is_dir() and (p / "SKILL.md").is_file()
        )

    def _read_cached(self, path: Path) -> str:
        if path not in self._cache:
            self._cache[path] = path.read_text(encoding="utf-8")
        return self._cache[path]
