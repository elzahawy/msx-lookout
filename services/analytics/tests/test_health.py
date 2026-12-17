from __future__ import annotations

from max_analytics.db import Database, make_engine
from max_analytics.main import create_app
from tests.conftest import make_settings


def test_health_is_up(h):
    res = h.client.get("/api/v1/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["service"] == "max-analytics"
    assert body["env"] == "test"


def test_health_is_versioned_under_api_v1(h):
    assert h.client.get("/health").status_code == 404
    assert h.client.get("/api/v1/health").status_code == 200


def test_ready_when_database_answers(h):
    res = h.client.get("/api/v1/ready")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"]["status"] == "ok"
    assert body["checks"]["database"]["latency_ms"] is not None


def test_ready_503_when_database_unreachable(tmp_path):
    from fastapi.testclient import TestClient

    # a database path inside a directory that does not exist cannot be opened
    bad = Database(make_engine(f"sqlite:///{(tmp_path / 'missing' / 'x.db').as_posix()}"))
    app = create_app(make_settings(tmp_path), database=bad, run_migrations=False)
    res = TestClient(app).get("/api/v1/ready")
    assert res.status_code == 503
    db = res.json()["checks"]["database"]
    assert db["status"] == "error"
    assert db["detail"].startswith("database unavailable")
    assert str(tmp_path) not in res.text  # no filesystem details leak
