"""Brute-force protection, rate limits, headers, audit trail and secret hygiene."""

from __future__ import annotations

import json
import logging

from sqlalchemy import select

from max_analytics.models import AuditLog
from max_analytics.security.crypto import DecryptionError, FieldCipher
from max_analytics.security.ratelimit import RateLimiter
from tests.conftest import PASSWORD

A = "alice@example.com"


def test_account_locks_after_repeated_failures(harness_factory):
    h = harness_factory(max_failed_logins=3, rate_limit_auth_per_minute=100)
    h.register(A)
    for _ in range(3):
        assert h.client.post("/api/v1/auth/login", json={"email": A, "password": "wrong-pass-0000"}).status_code == 401
    # even the correct password is refused while locked
    r = h.client.post("/api/v1/auth/login", json={"email": A, "password": PASSWORD})
    assert r.status_code == 423 and r.json()["error"]["code"] == "account_locked"


def test_failed_logins_are_persisted_and_audited(h):
    h.register(A)
    h.client.post("/api/v1/auth/login", json={"email": A, "password": "wrong-pass-0000"})
    with h.app.state.database.transaction() as s:
        events = [r.event for r in s.scalars(select(AuditLog).order_by(AuditLog.id))]
    assert events[:2] == ["user.registered", "user.email_verified"]
    assert "login.failure" in events


def test_login_rate_limited_per_ip(harness_factory):
    h = harness_factory(rate_limit_auth_per_minute=5, max_failed_logins=100)
    codes = [
        h.client.post("/api/v1/auth/login", json={"email": "x@example.com", "password": "whatever-123"}).status_code
        for _ in range(7)
    ]
    assert codes[:5] == [401] * 5
    assert codes[5:] == [429, 429]


def test_global_api_rate_limit(harness_factory):
    h = harness_factory(rate_limit_api_per_minute=10)
    codes = [h.client.get("/api/v1/health").status_code for _ in range(12)]
    assert codes.count(429) == 2
    r = h.client.get("/api/v1/health")
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


def test_rate_limiter_window_slides():
    now = [0.0]
    rl = RateLimiter(clock=lambda: now[0])
    assert [rl.hit("k", 2)[0] for _ in range(3)] == [True, True, False]
    now[0] = 61.0
    assert rl.hit("k", 2)[0] is True


def test_oversized_body_rejected(harness_factory):
    h = harness_factory(max_body_bytes=2048)
    r = h.client.post("/api/v1/auth/login", content=b"x" * 5000, headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_security_headers_present(h):
    r = h.client.get("/api/v1/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_audit_details_never_contain_secrets(h):
    from max_analytics.services import audit

    with h.app.state.database.transaction() as s:
        audit.record(s, "test.event", password="p", reset_token="t", note="fine", nested={"api_key": "k"})
    with h.app.state.database.transaction() as s:
        row = s.scalar(select(AuditLog).where(AuditLog.event == "test.event"))
    assert row.details == {
        "password": "[REDACTED]",
        "reset_token": "[REDACTED]",
        "note": "fine",
        "nested": {"api_key": "[REDACTED]"},
    }


def test_passwords_and_tokens_never_logged(h, caplog):
    caplog.set_level(logging.DEBUG)
    h.register(A)
    token = h.login(A)["token"]
    text = "\n".join(r.getMessage() + json.dumps(r.__dict__, default=str) for r in caplog.records)
    assert PASSWORD not in text
    assert token not in text


def test_field_cipher_detects_tampering_and_wrong_key():
    c = FieldCipher("a-master-secret-of-decent-length")
    enc = c.encrypt("JBSWY3DPEHPK3PXP")
    assert c.decrypt(enc) == "JBSWY3DPEHPK3PXP"
    assert enc != c.encrypt("JBSWY3DPEHPK3PXP")  # random IV per message
    import pytest

    with pytest.raises(DecryptionError):
        FieldCipher("another-master-secret-entirely").decrypt(enc)
    with pytest.raises(DecryptionError):
        c.decrypt(enc[:-4] + "AAAA")


def test_password_hashes_are_argon2id(h):
    from max_analytics.models import User

    h.register(A)
    with h.app.state.database.transaction() as s:
        user = s.scalar(select(User).where(User.email == A))
    assert user.password_hash.startswith("$argon2id$")
    assert PASSWORD not in user.password_hash


def test_success_is_only_reported_after_saving(h, monkeypatch):
    """The answer must wait for the commit: otherwise a failed save looks like a success, and
    a page that reloads at once still sees the old data."""
    from sqlalchemy.orm import Session

    who = h.user("alice@example.com")

    def broken(_self):
        raise RuntimeError("disk full")

    monkeypatch.setattr(Session, "commit", broken)
    r = h.client.post("/api/v1/me/watchlist", headers=who, json={"symbol": "MSX:BKMB"})
    assert r.status_code == 500
