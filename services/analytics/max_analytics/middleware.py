"""HTTP middleware: request ID + access log, security headers, body-size limit and a
global per-IP rate limit for the API.

A caller-supplied X-Request-ID is reused only if it is a short, safe token, so it can't
be used to inject content into logs. Otherwise a fresh UUID is generated.
"""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .errors import error_body
from .logging_setup import request_id_var

log = logging.getLogger("max_analytics.access")
# the last part of a webhook address is a secret
_SECRET_PATH = re.compile(r"(/webhooks/[^/]+/).+")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# Strict by default. Pages that embed third-party widgets (TradingView) extend this
# per route via the `csp_extra` request state set by their handler.
BASE_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get("x-request-id", "")
        rid = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(rid)
        started = time.perf_counter()
        status = 500
        try:
            response = await self._guarded(request, call_next)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            _security_headers(request, response)
            return response
        finally:
            # path only — query strings can carry tokens and are not logged
            log.info(
                "request",
                extra={
                    "method": request.method,
                    "path": _SECRET_PATH.sub(r"\1[hidden]", request.url.path),
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id_var.reset(token)

    async def _guarded(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        settings = request.app.state.settings
        # body size: reject early on a declared oversize body
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > settings.max_body_bytes:
            return JSONResponse(error_body("payload_too_large", "request body too large"), status_code=413)
        # global API rate limit per client IP
        if request.url.path.startswith("/api/"):
            ip = request.client.host if request.client else "unknown"
            ok, retry = request.app.state.rate_limiter.hit(f"api:{ip}", settings.rate_limit_api_per_minute)
            if not ok:
                return JSONResponse(
                    error_body("rate_limited", "too many requests"),
                    status_code=429,
                    headers={"Retry-After": str(int(retry) + 1)},
                )
        try:
            return await call_next(request)
        except Exception as exc:
            # Handled here, not only by the app-level handler: Starlette runs that one
            # outside this middleware, after the request ID has been cleared.
            log.exception("unhandled error", extra={"error_type": type(exc).__name__})
            return JSONResponse(error_body("internal_error", "internal server error"), status_code=500)


def _security_headers(request: Request, response: Response) -> None:
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if request.url.path.startswith("/api/"):
        h.setdefault("Cache-Control", "no-store")
    h.setdefault("Content-Security-Policy", BASE_CSP)
    if request.app.state.settings.app_env == "production":
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
