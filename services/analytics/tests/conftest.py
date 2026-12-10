from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from max_analytics.config import Settings
from max_analytics.db import Database
from max_analytics.main import create_app

FAKE_URL = "https://example-project.supabase.co"
FAKE_KEY = "test-service-key-not-real"


def make_settings(**overrides: object) -> Settings:
    base: dict[str, object] = {"app_env": "test", "log_level": "INFO", "_env_file": None}
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def configured_settings() -> Settings:
    return make_settings(supabase_url=FAKE_URL, supabase_service_role_key=SecretStr(FAKE_KEY))


@pytest.fixture
def client_factory() -> Callable[..., TestClient]:
    def _make(
        settings: Settings | None = None,
        handler: Callable[[httpx.Request], httpx.Response] | None = None,
    ) -> TestClient:
        settings = settings or make_settings()
        transport = httpx.MockTransport(handler) if handler else None
        app = create_app(settings, Database(settings, transport=transport))
        return TestClient(app, raise_server_exceptions=False)

    return _make
