from __future__ import annotations

import json
import logging

import pytest
from pydantic import SecretStr, ValidationError

from max_analytics.logging_setup import JsonFormatter, request_id_var
from tests.conftest import FAKE_KEY, configured_settings, make_settings


def test_database_not_configured_by_default():
    assert make_settings().database_configured is False


def test_database_configured_with_url_and_key():
    assert configured_settings().database_configured is True


def test_plain_http_rejected_except_localhost():
    with pytest.raises(ValidationError):
        make_settings(supabase_url="http://example-project.supabase.co")
    assert make_settings(supabase_url="http://localhost:54321").supabase_url == "http://localhost:54321"


def test_trailing_slash_trimmed():
    assert make_settings(supabase_url="https://x.supabase.co/").supabase_url == "https://x.supabase.co"


def test_secret_not_in_repr():
    s = make_settings(supabase_service_role_key=SecretStr(FAKE_KEY))
    assert FAKE_KEY not in repr(s)
    assert FAKE_KEY not in str(s.model_dump())


def test_cors_origin_list_parsing():
    assert make_settings(cors_origins=" https://a.example , ,https://b.example").cors_origin_list == [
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
