"""Database access through Supabase's REST API (PostgREST).

Phase 1 only needs a connectivity probe; later phases add typed queries here so no
other module talks to the database directly.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Literal

import httpx

from .config import Settings

CheckStatus = Literal["ok", "error", "not_configured"]


@dataclass(frozen=True)
class CheckResult:
    status: CheckStatus
    detail: str | None = None
    latency_ms: float | None = None


class Database:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._settings = settings
        self._transport = transport  # injectable for tests

    def _client(self) -> httpx.AsyncClient:
        key = self._settings.supabase_service_role_key
        if key is None or self._settings.supabase_url is None:
            raise RuntimeError("database is not configured")  # callers check database_configured first
        return httpx.AsyncClient(
            base_url=f"{self._settings.supabase_url}/rest/v1",
            headers={"apikey": key.get_secret_value(), "Authorization": f"Bearer {key.get_secret_value()}"},
            timeout=self._settings.db_timeout_seconds,
            transport=self._transport,
        )

    async def ping(self) -> CheckResult:
        """Run one tiny read against a real table. Never raises; never echoes secrets."""
        if not self._settings.database_configured:
            return CheckResult("not_configured", "MAX_SUPABASE_URL / MAX_SUPABASE_SERVICE_ROLE_KEY not set")
        started = time.perf_counter()
        try:
            async with self._client() as client:
                res = await client.get("/companies", params={"select": "ticker", "limit": "1"})
        except httpx.TimeoutException:
            return CheckResult("error", "database request timed out")
        except httpx.HTTPError as e:
            return CheckResult("error", f"database unreachable ({type(e).__name__})")
        latency = round((time.perf_counter() - started) * 1000, 1)
        if res.status_code != 200:
            return CheckResult("error", f"database returned HTTP {res.status_code}", latency)
        return CheckResult("ok", None, latency)
