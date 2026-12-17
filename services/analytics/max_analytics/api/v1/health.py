"""Health endpoints.

/health  — liveness: the process is up. No dependencies are touched.
/ready   — readiness: the database answers. 200 only when every check is "ok", else 503.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ... import __version__
from ...config import Settings
from ...deps import get_settings_dep

router = APIRouter(tags=["health"])


@router.get("/health")
def health(settings: Settings = Depends(get_settings_dep)) -> dict[str, str]:
    return {
        "status": "ok",
        "service": "max-analytics",
        "version": __version__,
        "env": settings.app_env,
        "time": datetime.now(UTC).isoformat(),
    }


@router.get("/ready")
def ready(request: Request) -> JSONResponse:
    result = request.app.state.database.ping()
    body = {
        "status": "ready" if result.status == "ok" else "not_ready",
        "checks": {
            "database": {"status": result.status, "detail": result.detail, "latency_ms": result.latency_ms},
        },
        "time": datetime.now(UTC).isoformat(),
    }
    return JSONResponse(body, status_code=200 if result.status == "ok" else 503)
