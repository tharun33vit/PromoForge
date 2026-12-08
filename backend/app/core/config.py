"""Application settings loaded from environment variables."""

from __future__ import annotations

import math

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for PromoForge."""

    app_name: str = "PromoForge"
    app_env: str = "development"
    debug: bool = True
    api_v1_prefix: str = "/api/v1"

    database_url: str = (
        "postgresql+psycopg2://promoforge:promoforge_dev_password@localhost:5432/promoforge"
    )
    optimizer_search_budget: int = Field(default=10_000, ge=1)
    optimizer_max_time_ms: float | None = Field(default=None, gt=0.0)
    rule_cache_refresh_interval_seconds: float = Field(default=2.0, gt=0.0)

    default_redemption_ttl_seconds: int = Field(default=900, ge=1)
    sweeper_enabled: bool = True
    sweeper_interval_seconds: float = Field(default=60.0, gt=0.0)

    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    @field_validator(
        "rule_cache_refresh_interval_seconds",
        "sweeper_interval_seconds",
        "optimizer_max_time_ms",
    )
    @classmethod
    def _validate_finite_positive_float(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("must be a finite positive number")
        return value

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
