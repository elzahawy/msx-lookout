"""Serves the MSX Lookout page (repo folder `web/`) from the MAX service.

Page and API then share one address, so the MAX tab needs no cross-origin access.

MAX sign-ins happen on a page that also shows Lookout's data, so an injected script must not
run there. The page's policy allows its own inline script by hash, the two chart libraries by
exact URL, and nothing else. Inline styles stay allowed because the page uses style attributes.
"""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, Response

from .errors import AppError

TRADINGVIEW = "https://www.tradingview-widget.com"  # the only site whose pages may be framed
NO_CACHE = {"Cache-Control": "no-cache"}  # always pick up edits; unchanged files aren't re-sent


def script_hashes(html: str) -> list[str]:
    """CSP sources for each inline script. Browsers hash the text with LF line endings."""
    return [
        f"'sha256-{base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()}'"
        for s in re.findall(r"<script>(.*?)</script>", html, re.S)
    ]


def page_csp(html: str) -> str:
    external = re.findall(r'<script src="(https://[^"]+)"', html)
    backend = re.findall(r"^var API = '(https://[^/']+)", html, re.M)
    return "; ".join(
        (
            "default-src 'self'",
            " ".join(("script-src 'self'", *external, *script_hashes(html))),
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
            "font-src 'self' https://fonts.gstatic.com",
            "img-src 'self' data: blob:",
            " ".join(("connect-src 'self'", *backend)),
            f"frame-src {TRADINGVIEW}",
            "object-src 'none'",
            "base-uri 'none'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        )
    )


def install_web(app: FastAPI, folder: Path) -> None:
    index = folder / "index.html"
    if not index.is_file():  # e.g. the service was deployed on its own
        return
    assets = {p.name: p for p in folder.iterdir() if p.is_file() and p != index}

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def page() -> Response:
        html = index.read_text(encoding="utf-8")  # text mode also turns CRLF into LF
        return Response(html, media_type="text/html", headers={**NO_CACHE, "Content-Security-Policy": page_csp(html)})

    @app.get("/{name}", include_in_schema=False)
    def asset(name: str) -> Response:
        if name not in assets:  # a fixed list: no path from the request ever reaches the disk
            raise AppError(404, "not_found", "Not Found")
        return FileResponse(assets[name], headers=NO_CACHE)
