"""Service configuration, read from environment variables (and an optional .env file).

Secrets are typed as SecretStr so they never appear in repr(), logs or error messages.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MAX_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Supabase REST endpoint and a server-side key. Both optional so the service can
    # start without them; /ready then reports the database as "not_configured".
    supabase_url: str | None = None
    supabase_service_role_key: SecretStr | None = None
    db_timeout_seconds: float = Field(default=5.0, gt=0, le=60)

    # Comma-separated list of browser origins allowed to call the API. Empty = no CORS.
    cors_origins: str = ""

    @field_validator("supabase_url")
    @classmethod
    def _https_only(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        v = v.rstrip("/")
        if (
            not v.startswith("https://")
            and not v.startswith("http://localhost")
            and not v.startswith("http://127.0.0.1")
        ):
            raise ValueError("supabase_url must use https (http is allowed only for localhost)")
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def database_configured(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_role_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
