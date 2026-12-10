"""MAX analytics service — application factory.

Run locally:  uvicorn max_analytics.main:app --reload --port 8100
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import __version__
from .api.v1 import router as v1_router
from .config import Settings, get_settings
from .db import Database
from .errors import install_error_handlers
from .logging_setup import configure_logging
from .middleware import RequestContextMiddleware

API_V1 = "/api/v1"


def create_app(settings: Settings | None = None, database: Database | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="MAX analytics",
        version=__version__,
        # interactive docs only outside production
        docs_url=None if settings.app_env == "production" else "/docs",
        redoc_url=None,
        openapi_url=None if settings.app_env == "production" else "/openapi.json",
    )
    app.state.settings = settings
    app.state.database = database or Database(settings)

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["GET", "POST"],
            allow_headers=["authorization", "content-type", "x-request-id"],
        )
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)
    app.include_router(v1_router, prefix=API_V1)
    return app


app = create_app()
