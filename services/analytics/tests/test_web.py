"""The Lookout page served by MAX: reachable, locked down, and nothing outside web/ exposed."""

from __future__ import annotations

import re

import pytest

from max_analytics.config import SERVICE_ROOT
from max_analytics.web import page_csp, script_hashes

WEB = SERVICE_ROOT.parent.parent / "web"


def directive(csp: str, name: str) -> str:
    return next(d for d in csp.split("; ") if d.startswith(name + " "))


def test_page_is_served_with_a_policy_that_blocks_injected_scripts(h):
    r = h.client.get("/")
    assert r.status_code == 200 and 'id="tb-max"' in r.text and "\r" not in r.text
    scripts = directive(r.headers["content-security-policy"], "script-src")
    assert "unsafe" not in scripts and "*" not in scripts
    assert len(script_hashes(r.text)) == 1 and script_hashes(r.text)[0] in scripts
    # chart libraries are allowed by exact file, not by whole CDN (anyone can publish to one)
    assert all(re.search(r"\.js$", s) for s in scripts.split() if s.startswith("https://"))
    assert r.headers["cache-control"] == "no-cache"


def test_changed_script_text_changes_the_hash():
    assert page_csp("<script>a</script>") != page_csp("<script>b</script>")


@pytest.mark.parametrize("name", ["max.js", "icon_32.png", "manifest.json"])
def test_assets_are_served(h, name):
    r = h.client.get(f"/{name}")
    assert r.status_code == 200 and r.content == (WEB / name).read_bytes()


@pytest.mark.parametrize(
    "path", ["/nope.js", "/..%2f.env", "/%2e%2e%2f.env", "/..%5c.env", "/.env", "/services/analytics/.env"]
)
def test_nothing_outside_the_web_folder_is_served(h, path):
    assert h.client.get(path).status_code == 404


def test_unknown_api_paths_still_answer_404(h):
    assert h.client.get("/api/v1/nope").status_code == 404
    assert h.client.post("/api/v1/nope").status_code == 404


def test_max_tab_never_builds_html_from_text():
    js = (WEB / "max.js").read_text(encoding="utf-8")
    code = "\n".join(line for line in js.splitlines() if not line.strip().startswith("//"))
    for risky in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "localStorage"):
        assert risky not in code, risky
