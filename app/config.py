"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized settings for InboundIQ.

    All secrets and provider credentials are read from environment variables
    or a local `.env` file and are never hardcoded in source code.
    """

    app_name: str = "InboundIQ"
    app_env: str = "development"
    app_version: str = "0.1.0"
    debug: bool = True

    # Provider-agnostic placeholders (providers will be configured later)
    llm_provider: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""

    search_provider: str = ""
    search_api_key: SecretStr = SecretStr("")

    # Stage 1: Lead Qualification category thresholds (out of 100).
    # - High:   overall_score >= qualification_high_threshold
    # - Medium: qualification_medium_threshold <= overall_score < qualification_high_threshold
    # - Low:    overall_score < qualification_medium_threshold
    qualification_high_threshold: int = Field(default=70, ge=0, le=100)
    qualification_medium_threshold: int = Field(default=40, ge=0, le=100)

    @model_validator(mode="after")
    def _validate_qualification_thresholds(self) -> "Settings":
        if self.qualification_medium_threshold > self.qualification_high_threshold:
            raise ValueError(
                "qualification_medium_threshold cannot exceed qualification_high_threshold."
            )
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
