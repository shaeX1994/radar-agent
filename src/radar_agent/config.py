"""Configuration management and model pricing/routing registry."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_project_root() -> Path:
    """Resolve the radar-agent/ project root directory."""
    return Path(__file__).resolve().parents[2]


class ModelTierConfig(BaseModel):
    provider: Literal["deepseek", "gemini", "mock"]
    model: str
    use_cases: list[str] = Field(default_factory=list)


class ModelPricing(BaseModel):
    input: float = 0.0
    output: float = 0.0


class ModelsRegistry(BaseModel):
    tiers: dict[str, ModelTierConfig] = Field(default_factory=dict)
    pricing_per_1m_tokens_usd: dict[str, ModelPricing] = Field(default_factory=dict)

    def estimate_cost_usd(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> float:
        pricing = self.pricing_per_1m_tokens_usd.get(model)
        if pricing is None:
            return 0.0
        cost = (prompt_tokens * pricing.input + completion_tokens * pricing.output) / 1_000_000.0
        return round(cost, 6)


class RadarSettings(BaseSettings):
    """Typed runtime settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    project_root: Path = Field(default_factory=default_project_root)
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    deepseek_api_key: str = Field(default="", alias="DEEPSEEK_API_KEY")
    deepseek_base_url: str = Field(
        default="https://api.deepseek.com",
        alias="DEEPSEEK_BASE_URL",
    )

    fast_provider: Literal["deepseek", "gemini", "mock"] = Field(
        default="deepseek",
        alias="RADAR_FAST_PROVIDER",
    )
    fast_model: str = Field(default="deepseek-chat", alias="RADAR_FAST_MODEL")
    strong_provider: Literal["deepseek", "gemini", "mock"] = Field(
        default="gemini",
        alias="RADAR_STRONG_PROVIDER",
    )
    strong_model: str = Field(default="gemini-2.5-pro", alias="RADAR_STRONG_MODEL")

    max_retries: int = Field(default=2, ge=0, le=5, alias="RADAR_MAX_RETRIES")
    max_evidence_retries: int = Field(default=1, ge=0, le=3, alias="RADAR_MAX_EVIDENCE_RETRIES")
    max_write_attempts: int = Field(default=4, ge=1, le=10, alias="RADAR_MAX_WRITE_ATTEMPTS")
    runs_dir: Path = Field(default=Path("runs"), alias="RADAR_RUNS_DIR")
    checkpoint_db: Path = Field(
        default=Path("runs/checkpoints.sqlite"),
        alias="RADAR_CHECKPOINT_DB",
    )
    kb_db: Path = Field(
        default=Path("runs/kb-index.sqlite"),
        alias="RADAR_KB_DB",
    )
    mock_mode: bool = Field(default=False, alias="RADAR_MOCK_MODE")
    request_timeout_s: float = Field(default=90.0, gt=0)
    http_max_retries: int = Field(default=4, ge=1, le=8)

    @property
    def configs_dir(self) -> Path:
        return self.project_root / "configs"

    @property
    def skills_dir(self) -> Path:
        return self.project_root / "skills"

    def resolved_runs_dir(self) -> Path:
        return self.runs_dir if self.runs_dir.is_absolute() else self.project_root / self.runs_dir

    def resolved_checkpoint_db(self) -> Path:
        return (
            self.checkpoint_db
            if self.checkpoint_db.is_absolute()
            else self.project_root / self.checkpoint_db
        )

    def resolved_kb_db(self) -> Path:
        return self.kb_db if self.kb_db.is_absolute() else self.project_root / self.kb_db

    def secrets_list(self) -> list[str]:
        return [s for s in (self.gemini_api_key, self.deepseek_api_key) if s]

    def load_models_registry(self) -> ModelsRegistry:
        path = self.configs_dir / "models.yaml"
        if not path.is_file():
            return ModelsRegistry()
        raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return ModelsRegistry.model_validate(raw)
