"""Health endpoints.

/health  — liveness: the process is up. No dependencies are touched.
/ready   — readiness: dependencies answer. 200 only when every check is "ok", else 503.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ... import __version__
from ...config import Settings
from ...db import Database

router = APIRouter(tags=["health"])


def get_database(request: Request) -> Database:
    return request.app.state.database


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


@router.get("/health")
async def health(settings: Settings = Depends(get_app_settings)) -> dict[str, str]:
    return {
        "status": "ok",
        "service": "max-analytics",
        "version": __version__,
        "env": settings.app_env,
        "time": datetime.now(UTC).isoformat(),
    }


@router.get("/ready")
async def ready(db: Database = Depends(get_database)) -> JSONResponse:
    result = await db.ping()
    body = {
        "status": "ready" if result.status == "ok" else "not_ready",
        "checks": {
            "database": {"status": result.status, "detail": result.detail, "latency_ms": result.latency_ms},
        },
        "time": datetime.now(UTC).isoformat(),
    }
    return JSONResponse(body, status_code=200 if result.status == "ok" else 503)
