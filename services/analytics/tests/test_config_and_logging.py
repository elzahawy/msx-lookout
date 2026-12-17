from __future__ import annotations

import json
import logging

import pytest
from pydantic import SecretStr, ValidationError

from max_analytics.logging_setup import JsonFormatter, request_id_var
from tests.conftest import make_settings

FAKE_KEY = "test-secret-key-not-real-0123456789"


def test_default_database_is_sqlite_in_data_dir(tmp_path):
    s = make_settings(None, data_dir=tmp_path)
    assert s.resolved_database_url == f"sqlite:///{(tmp_path / 'max.db').as_posix()}"


def test_dev_secret_key_generated_once_and_reused(tmp_path):
    s = make_settings(tmp_path)
    k1 = s.resolved_secret_key()
    k2 = make_settings(tmp_path).resolved_secret_key()
    assert k1 == k2 and len(k1) >= 32


def test_production_requires_secret_key_and_real_email(tmp_path):
    with pytest.raises(ValidationError):
        make_settings(tmp_path, app_env="production")
    with pytest.raises(ValidationError):
        make_settings(tmp_path, app_env="production", secret_key="x" * 40)  # outbox email not allowed
    make_settings(tmp_path, app_env="production", secret_key="x" * 40, email_backend="smtp", smtp_host="h")


def test_secret_not_in_repr(tmp_path):
    s = make_settings(tmp_path, secret_key=SecretStr(FAKE_KEY))
    assert FAKE_KEY not in repr(s)
    assert FAKE_KEY not in str(s.model_dump())


def test_cors_origin_list_parsing():
    assert make_settings(None, cors_origins=" https://a.example , ,https://b.example").cors_origin_list == [
        "https://a.example",
        "https://b.example",
    ]


def _format(**extra: object) -> dict[str, object]:
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "hello %s", ("world",), None)
    for k, v in extra.items():
        setattr(record, k, v)
    return json.loads(JsonFormatter().format(record))


def test_log_line_is_json_with_request_id():
    token = request_id_var.set("rid-1")
    try:
        line = _format(path="/api/v1/health")
    finally:
        request_id_var.reset(token)
    assert line["msg"] == "hello world"
    assert line["level"] == "INFO"
    assert line["request_id"] == "rid-1"
    assert line["path"] == "/api/v1/health"


def test_sensitive_log_fields_are_redacted():
    line = _format(api_key=FAKE_KEY, authorization="Bearer x", user_password="p")
    assert line["api_key"] == "[REDACTED]"
    assert line["authorization"] == "[REDACTED]"
    assert line["user_password"] == "[REDACTED]"
    assert FAKE_KEY not in json.dumps(line)
