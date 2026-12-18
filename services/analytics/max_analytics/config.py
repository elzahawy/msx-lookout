"""Service configuration, read from environment variables (and an optional .env file).

Secrets are typed as SecretStr so they never appear in repr(), logs or error messages.
"""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SERVICE_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MAX_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Local data directory: SQLite database, dev email outbox, exports, backups.
    data_dir: Path = SERVICE_ROOT / "data"
    # SQLAlchemy URL. Default: SQLite file inside data_dir.
    database_url: str | None = None

    # Master secret for field encryption (MFA secrets). Required in production.
    # In development a random key is generated once and stored in data_dir/secret.key.
    secret_key: SecretStr | None = None

    # Sessions
    session_idle_minutes: int = Field(default=12 * 60, ge=5)
    session_absolute_hours: int = Field(default=7 * 24, ge=1)

    # Login protection
    max_failed_logins: int = Field(default=10, ge=3)
    lockout_minutes: int = Field(default=15, ge=1)

    # Rate limits (requests per minute per client IP)
    rate_limit_auth_per_minute: int = Field(default=20, ge=1)
    rate_limit_api_per_minute: int = Field(default=600, ge=10)

    # Public base URL used in email links
    public_base_url: str = "http://127.0.0.1:8100"

    # Email delivery: "outbox" writes messages to data_dir/outbox (development only);
    # "smtp" sends through an SMTP server.
    email_backend: Literal["outbox", "smtp"] = "outbox"
    email_from: str = "MAX <no-reply@localhost>"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None

    # Comma-separated list of browser origins allowed to call the API. Empty = no CORS.
    cors_origins: str = ""

    # Market data sources. Crypto (Binance) and forex (ECB) need no key.
    twelvedata_api_key: SecretStr | None = None
    # MSX prices come from an undocumented website endpoint: the owner must opt in.
    msx_unofficial_api: bool = False
    # Made-up prices for demos and tests; refused in production.
    enable_simulated_data: bool = False

    # AI assistant. Questions and the market data they need are sent to the AI provider, and
    # each question costs money on the owner's account.
    anthropic_api_key: SecretStr | None = None
    ai_model: str = "claude-opus-5-5"
    ai_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    ai_questions_per_day: int = Field(default=50, ge=1)  # per user

    # Price alerts are checked while MAX runs. Only symbols with an active alert are fetched.
    alerts_enabled: bool = True
    alerts_interval_seconds: int = Field(default=60, ge=15)
    # Public https address that forwards to this service, needed for TradingView webhooks
    webhook_public_url: str | None = None

    # Background updates (prices, company announcements)
    scheduler_enabled: bool = False
    scheduler_interval_seconds: int = Field(default=300, ge=30)

    # Max request body in bytes (protects every endpoint, including webhooks)
    max_body_bytes: int = Field(default=1_000_000, ge=1024)

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.app_env == "production":
            if self.secret_key is None or len(self.secret_key.get_secret_value()) < 32:
                raise ValueError("MAX_SECRET_KEY (>= 32 chars) is required in production")
            if self.email_backend == "outbox":
                raise ValueError("the outbox email backend is for development only; configure smtp")
            if self.enable_simulated_data:
                raise ValueError("simulated market data is not allowed in production")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'max.db').as_posix()}"

    def resolved_secret_key(self) -> str:
        if self.secret_key is not None:
            return self.secret_key.get_secret_value()
        # development/test: one random key per data directory, never committed
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / "secret.key"
        if not path.exists():
            path.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        return path.read_text(encoding="utf-8").strip()


@lru_cache
def get_settings() -> Settings:
    return Settings()
