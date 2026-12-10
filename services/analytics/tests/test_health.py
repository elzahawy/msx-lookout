from __future__ import annotations

import httpx

from tests.conftest import FAKE_KEY, configured_settings


def test_health_is_up_without_any_dependency(client_factory):
    res = client_factory().get("/api/v1/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["service"] == "max-analytics"
    assert body["env"] == "test"


def test_health_is_versioned_under_api_v1(client_factory):
    client = client_factory()
    assert client.get("/health").status_code == 404
    assert client.get("/api/v1/health").status_code == 200


def test_ready_without_database_config_is_503_not_configured(client_factory):
    res = client_factory().get("/api/v1/ready")
    assert res.status_code == 503
    body = res.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"]["status"] == "not_configured"


def test_ready_ok_when_database_answers(client_factory):
    seen: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["path"] = req.url.path
        seen["query"] = dict(req.url.params)
        seen["apikey"] = req.headers.get("apikey")
        seen["auth"] = req.headers.get("authorization")
        return httpx.Response(200, json=[{"ticker": "BKMB"}])

    res = client_factory(configured_settings(), handler).get("/api/v1/ready")
    assert res.status_code == 200
    assert res.json()["status"] == "ready"
    assert res.json()["checks"]["database"]["status"] == "ok"
    # the probe is one tiny read on a real table, authenticated server-side
    assert seen["path"] == "/rest/v1/companies"
    assert seen["query"] == {"select": "ticker", "limit": "1"}
    assert seen["apikey"] == FAKE_KEY
    assert seen["auth"] == f"Bearer {FAKE_KEY}"


def test_ready_503_when_database_returns_error(client_factory):
    res = client_factory(configured_settings(), lambda _: httpx.Response(500, text="boom")).get("/api/v1/ready")
    assert res.status_code == 503
    db = res.json()["checks"]["database"]
    assert db["status"] == "error"
    assert db["detail"] == "database returned HTTP 500"


def test_ready_503_when_database_unreachable(client_factory):
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=req)

    res = client_factory(configured_settings(), handler).get("/api/v1/ready")
    assert res.status_code == 503
    assert res.json()["checks"]["database"]["detail"] == "database unreachable (ConnectError)"


def test_ready_503_on_timeout(client_factory):
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=req)

    res = client_factory(configured_settings(), handler).get("/api/v1/ready")
    assert res.status_code == 503
    assert res.json()["checks"]["database"]["detail"] == "database request timed out"


def test_ready_never_leaks_the_key(client_factory):
    res = client_factory(configured_settings(), lambda _: httpx.Response(401, text=FAKE_KEY)).get("/api/v1/ready")
    assert FAKE_KEY not in res.text
