from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import httpx
import httpx2
import pyotp
import pytest
from fastapi.testclient import TestClient

from max_analytics.config import Settings
from max_analytics.main import create_app
from max_analytics.services.email import OutboxMailer

PASSWORD = "correct-horse-battery-9"


def make_settings(tmp: Path | None = None, **overrides: object) -> Settings:
    base: dict[str, object] = {"app_env": "test", "log_level": "WARNING", "_env_file": None}
    if tmp is not None:
        base["data_dir"] = tmp
        base["database_url"] = f"sqlite:///{(tmp / 'test.db').as_posix()}"
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


class Harness:
    """A running app on a fresh SQLite file, plus helpers to drive real auth flows."""

    def __init__(self, tmp: Path, providers: dict | None = None, llm: object = None, **overrides: object) -> None:
        self.settings = make_settings(tmp, **overrides)
        self.outbox = OutboxMailer(tmp / "outbox")
        self.app = create_app(self.settings, mailer=self.outbox, providers=providers, llm=llm)  # type: ignore[arg-type]
        self.client = TestClient(self.app, raise_server_exceptions=False)

    def last_token(self, kind: str) -> str:
        """Token from the newest dev-outbox email whose link contains '#/<kind>?token='."""
        for msg in reversed(self.outbox.messages()):
            m = re.search(rf"#/{kind}\?token=([A-Za-z0-9_-]+)", msg["text"])
            if m:
                return m.group(1)
        raise AssertionError(f"no {kind} email in outbox")

    def register(self, email: str, password: str = PASSWORD, verify: bool = True) -> None:
        r = self.client.post("/api/v1/auth/register", json={"email": email, "password": password})
        assert r.status_code == 202, r.text
        if verify:
            r = self.client.post("/api/v1/auth/verify-email", json={"token": self.last_token("verify")})
            assert r.status_code == 200, r.text

    def login(self, email: str, password: str = PASSWORD) -> dict:
        r = self.client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return r.json()

    def user(self, email: str, password: str = PASSWORD) -> dict[str, str]:
        """Register + verify + login; returns auth headers."""
        self.register(email, password)
        return {"Authorization": f"Bearer {self.login(email, password)['token']}"}

    def make_admin(self, email: str) -> None:
        from sqlalchemy import select

        from max_analytics.models import User

        with self.app.state.database.transaction() as s:
            s.scalar(select(User).where(User.email == email)).role = "admin"

    def enable_mfa(self, headers: dict[str, str]) -> tuple[pyotp.TOTP, list[str]]:
        secret = self.client.post("/api/v1/auth/mfa/setup", headers=headers).json()["secret"]
        totp = pyotp.TOTP(secret)
        r = self.client.post("/api/v1/auth/mfa/enable", headers=headers, json={"code": totp.now()})
        assert r.status_code == 200, r.text
        return totp, r.json()["recovery_codes"]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Tests must never reach a real data source; provider tests inject their own transport."""

    def refuse(self, request):
        raise AssertionError(f"test tried to reach {request.url.host}")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", refuse)


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


@pytest.fixture
def harness_factory(tmp_path: Path) -> Callable[..., Harness]:
    counter = {"n": 0}

    def _make(**overrides: object) -> Harness:
        counter["n"] += 1
        d = tmp_path / f"h{counter['n']}"
        d.mkdir()
        return Harness(d, **overrides)

    return _make
