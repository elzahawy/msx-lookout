"""Migrations must match the models, upgrade idempotently, and the CLI must work."""

from __future__ import annotations

import sqlite3

from sqlalchemy import inspect

from max_analytics import cli
from max_analytics.config import get_settings
from max_analytics.db import make_engine
from max_analytics.migrate import check_models_match, upgrade_to_head


def test_migrations_create_schema_matching_models(tmp_path):
    engine = make_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    upgrade_to_head(engine)
    upgrade_to_head(engine)  # idempotent
    check_models_match(engine)  # raises if a model change has no migration
    tables = set(inspect(engine).get_table_names())
    assert {"users", "auth_sessions", "email_tokens", "audit_log", "watchlist_items", "price_alerts"} <= tables
    assert {"instruments", "candles", "quotes", "ingestion_runs", "corporate_actions"} <= tables


def test_sqlite_runs_with_foreign_keys_and_wal(tmp_path):
    engine = make_engine(f"sqlite:///{(tmp_path / 'p.db').as_posix()}")
    with engine.connect() as c:
        assert c.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert c.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"


def _cli_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MAX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MAX_APP_ENV", "test")
    get_settings.cache_clear()


def test_cli_create_admin_and_backup(monkeypatch, tmp_path, capsys):
    import io

    _cli_env(monkeypatch, tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("operator-strong-pass-1\n"))
    assert cli.main(["create-admin", "Ops@Example.com", "--password-stdin"]) == 0
    out = tmp_path / "b.db"
    assert cli.main(["backup", "--out", str(out)]) == 0
    with sqlite3.connect(out) as c:
        row = c.execute("select email, role, email_verified_at is not null from users").fetchone()
    assert row == ("ops@example.com", "admin", 1)
    assert "verified" in capsys.readouterr().out
    get_settings.cache_clear()


def test_cli_rejects_weak_admin_password(monkeypatch, tmp_path):
    import io

    import pytest

    from max_analytics.security.passwords import WeakPassword

    _cli_env(monkeypatch, tmp_path)
    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    with pytest.raises(WeakPassword):
        cli.main(["create-admin", "ops@example.com", "--password-stdin"])
    get_settings.cache_clear()
