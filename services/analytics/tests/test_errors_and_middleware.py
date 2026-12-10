from __future__ import annotations

from fastapi.testclient import TestClient

from max_analytics.errors import AppError
from max_analytics.main import create_app
from tests.conftest import make_settings


def _app_with_test_routes() -> TestClient:
    app = create_app(make_settings())

    @app.get("/api/v1/_test/boom")
    async def boom() -> None:
        raise RuntimeError("db at 10.0.0.5 said: password authentication failed")

    @app.get("/api/v1/_test/app-error")
    async def app_error() -> None:
        raise AppError(409, "duplicate_signal", "signal already exists")

    @app.get("/api/v1/_test/needs-int")
    async def needs_int(n: int) -> dict[str, int]:
        return {"n": n}

    return TestClient(app, raise_server_exceptions=False)


def test_unknown_route_uses_error_envelope(client_factory):
    res = client_factory().get("/api/v1/nope")
    assert res.status_code == 404
    err = res.json()["error"]
    assert err["code"] == "not_found"
    assert err["request_id"] == res.headers["x-request-id"]


def test_unhandled_exception_is_generic_500_with_request_id():
    res = _app_with_test_routes().get("/api/v1/_test/boom")
    assert res.status_code == 500
    err = res.json()["error"]
    assert err == {"code": "internal_error", "message": "internal server error", "request_id": err["request_id"]}
    assert err["request_id"] and err["request_id"] == res.headers["x-request-id"]
    # internal details stay server-side
    assert "10.0.0.5" not in res.text and "password" not in res.text


def test_app_error_keeps_its_status_and_code():
    res = _app_with_test_routes().get("/api/v1/_test/app-error")
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "duplicate_signal"
    assert res.json()["error"]["message"] == "signal already exists"


def test_validation_error_names_the_field_only():
    res = _app_with_test_routes().get("/api/v1/_test/needs-int?n=abc")
    assert res.status_code == 422
    err = res.json()["error"]
    assert err["code"] == "validation_error"
    assert "query.n" in err["message"]
    assert "abc" not in err["message"]


def test_safe_request_id_is_echoed(client_factory):
    res = client_factory().get("/api/v1/health", headers={"X-Request-ID": "abc-123"})
    assert res.headers["x-request-id"] == "abc-123"


def test_unsafe_request_id_is_replaced(client_factory):
    res = client_factory().get("/api/v1/health", headers={"X-Request-ID": 'x"}\n{"level":"FAKE'})
    rid = res.headers["x-request-id"]
    assert rid != 'x"}\n{"level":"FAKE'
    assert len(rid) == 32 and rid.isalnum()


def test_no_cors_headers_unless_origins_configured(client_factory):
    res = client_factory().get("/api/v1/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in res.headers


def test_cors_allows_only_configured_origins(client_factory):
    client = client_factory(make_settings(cors_origins="https://app.example"))
    ok = client.get("/api/v1/health", headers={"Origin": "https://app.example"})
    bad = client.get("/api/v1/health", headers={"Origin": "https://evil.example"})
    assert ok.headers.get("access-control-allow-origin") == "https://app.example"
    assert "access-control-allow-origin" not in bad.headers


def test_docs_hidden_in_production():
    client = TestClient(create_app(make_settings(app_env="production")))
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
