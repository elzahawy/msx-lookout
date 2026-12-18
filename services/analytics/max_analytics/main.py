"""MAX analytics service — application factory.

Run locally:  uvicorn max_analytics.main:create_default_app --factory --port 8100
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse

from . import __version__
from .ai.assistant import Assistant
from .ai.provider import LlmProvider, build_llm
from .api.v1 import router as v1_router
from .config import SERVICE_ROOT, Settings, get_settings
from .db import Database, make_engine
from .errors import install_error_handlers
from .logging_setup import configure_logging
from .market.catalog import sync_catalog
from .market.providers import Provider, build_providers
from .market.scheduler import MarketScheduler
from .market.service import MarketDataService
from .middleware import RequestContextMiddleware
from .migrate import upgrade_to_head
from .security.crypto import FieldCipher
from .security.ratelimit import RateLimiter
from .services.alerts import AlertWatcher
from .services.email import Mailer, make_mailer
from .web import install_web, script_hashes

API_V1 = "/api/v1"
WEB_DIR = SERVICE_ROOT.parent.parent / "web"


def create_app(
    settings: Settings | None = None,
    database: Database | None = None,
    mailer: Mailer | None = None,
    run_migrations: bool = True,
    providers: dict[str, Provider] | None = None,
    llm: LlmProvider | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    if database is None:
        database = Database(make_engine(settings.resolved_database_url))
    if run_migrations:
        upgrade_to_head(database.engine)
        with database.transaction() as db:
            sync_catalog(db, include_simulated=settings.enable_simulated_data)

    market = MarketDataService(database, build_providers(settings) if providers is None else providers)
    scheduler = MarketScheduler(market, settings.scheduler_interval_seconds)
    mailer = mailer or make_mailer(settings)
    watcher = AlertWatcher(market, mailer, settings.alerts_interval_seconds)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if settings.scheduler_enabled:
            scheduler.start()
        if settings.alerts_enabled:
            watcher.start()
        yield
        scheduler.stop()
        watcher.stop()

    app = FastAPI(
        title="MAX analytics",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,  # served by _install_docs, outside production only
        redoc_url=None,
        openapi_url=None if settings.app_env == "production" else "/openapi.json",
    )
    app.state.settings = settings
    app.state.database = database
    app.state.market = market
    app.state.assistant = Assistant(market, llm or build_llm(settings), settings.ai_questions_per_day)
    app.state.cipher = FieldCipher(settings.resolved_secret_key())
    app.state.mailer = mailer
    app.state.alert_watcher = watcher
    app.state.rate_limiter = RateLimiter()

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["authorization", "content-type", "x-request-id"],
        )
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app)
    app.include_router(v1_router, prefix=API_V1)
    if settings.app_env != "production":
        _install_docs(app)
    install_web(app, WEB_DIR)  # last: it answers any other top-level path
    return app


def _install_docs(app: FastAPI) -> None:
    """Interactive API docs for development. They need files from a CDN and one inline
    script, which the normal CSP forbids; this page alone allows that CDN and exactly that
    script, identified by its hash."""
    page = get_swagger_ui_html(openapi_url="/openapi.json", title=app.title, swagger_favicon_url="data:,")
    html = bytes(page.body).decode("utf-8")
    hashes = " ".join(script_hashes(html))
    csp = (
        f"default-src 'self'; script-src https://cdn.jsdelivr.net {hashes}; "
        "style-src https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )

    @app.get("/docs", include_in_schema=False)
    def docs() -> HTMLResponse:
        return HTMLResponse(html, headers={"Content-Security-Policy": csp})


def create_default_app() -> FastAPI:  # pragma: no cover - entry point for uvicorn --factory
    return create_app()
