"""Request ID + access logging.

A caller-supplied X-Request-ID is reused only if it is a short, safe token, so it can't
be used to inject content into logs. Otherwise a fresh UUID is generated. The ID is
echoed back in the response header and attached to every log line for the request.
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
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = request.headers.get("x-request-id", "")
        rid = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_var.set(rid)
        started = time.perf_counter()
        status = 500
        try:
            try:
                response = await call_next(request)
            except Exception as exc:
                # Handled here, not only by the app-level handler: Starlette runs that one
                # outside this middleware, after the request ID has been cleared.
                log.exception("unhandled error", extra={"error_type": type(exc).__name__})
                response = JSONResponse(error_body("internal_error", "internal server error"), status_code=500)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            # path only — query strings can carry tokens and are not logged
            log.info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_id_var.reset(token)
