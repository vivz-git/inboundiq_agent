"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pydantic import SecretStr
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

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
