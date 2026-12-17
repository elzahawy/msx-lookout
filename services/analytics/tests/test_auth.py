"""End-to-end auth flows through the real HTTP API and a real SQLite database."""

from __future__ import annotations

import pyotp
from sqlalchemy import select

from max_analytics.models import AuthSession, User
from tests.conftest import PASSWORD

A = "alice@example.com"


def test_register_verify_login_me_logout(h):
    h.register(A)
    body = h.login(A)
    assert body["status"] == "ok" and len(body["token"]) >= 40
    headers = {"Authorization": f"Bearer {body['token']}"}

    me = h.client.get("/api/v1/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == A and me.json()["role"] == "user" and me.json()["email_verified"] is True

    assert h.client.post("/api/v1/auth/logout", headers=headers).status_code == 200
    assert h.client.get("/api/v1/me", headers=headers).status_code == 401


def test_login_blocked_until_email_verified(h):
    h.register(A, verify=False)
    r = h.client.post("/api/v1/auth/login", json={"email": A, "password": PASSWORD})
    assert r.status_code == 403 and r.json()["error"]["code"] == "email_not_verified"


def test_verification_token_is_single_use(h):
    h.register(A, verify=False)
    token = h.last_token("verify")
    assert h.client.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 200
    r = h.client.post("/api/v1/auth/verify-email", json={"token": token})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_token"


def test_email_is_case_insensitive(h):
    h.register("Alice@Example.COM")
    assert h.login("alice@example.com")["status"] == "ok"


def test_weak_and_invalid_inputs_rejected(h):
    r = h.client.post("/api/v1/auth/register", json={"email": A, "password": "short"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "weak_password"
    r = h.client.post("/api/v1/auth/register", json={"email": A, "password": "password1234"})
    assert r.json()["error"]["code"] == "weak_password"
    r = h.client.post("/api/v1/auth/register", json={"email": "not-an-email", "password": PASSWORD})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_email"
    r = h.client.post("/api/v1/auth/register", json={"email": A, "password": PASSWORD, "role": "admin"})
    assert r.status_code == 422  # unknown fields (e.g. self-assigned role) are refused


def test_registration_does_not_reveal_existing_accounts(h):
    h.register(A)
    first_mails = len(h.outbox.messages())
    r = h.client.post("/api/v1/auth/register", json={"email": A, "password": "another-strong-pass-77"})
    assert r.status_code == 202  # same answer as a fresh registration
    newest = h.outbox.messages()[-1]
    assert len(h.outbox.messages()) == first_mails + 1
    assert newest["to"] == A and "attempted" in newest["text"]  # the real owner is told instead
    assert h.login(A)["status"] == "ok"  # and the original password still works


def test_wrong_password_and_unknown_email_look_identical(h):
    h.register(A)
    wrong = h.client.post("/api/v1/auth/login", json={"email": A, "password": "wrong-password-123"})
    unknown = h.client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["code"] == unknown.json()["error"]["code"] == "invalid_credentials"
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]


def test_password_reset_flow_revokes_sessions(h):
    headers = h.user(A)
    assert h.client.post("/api/v1/auth/password/forgot", json={"email": A}).status_code == 202
    token = h.last_token("reset")
    new_pw = "brand-new-secret-phrase-42"
    r = h.client.post("/api/v1/auth/password/reset", json={"token": token, "new_password": new_pw})
    assert r.status_code == 200
    assert h.client.get("/api/v1/me", headers=headers).status_code == 401  # old session gone
    assert h.client.post("/api/v1/auth/login", json={"email": A, "password": PASSWORD}).status_code == 401
    assert h.login(A, new_pw)["status"] == "ok"
    # token cannot be reused
    r = h.client.post("/api/v1/auth/password/reset", json={"token": token, "new_password": "yet-another-pass-99"})
    assert r.status_code == 400


def test_forgot_password_for_unknown_email_is_silent(h):
    r = h.client.post("/api/v1/auth/password/forgot", json={"email": "ghost@example.com"})
    assert r.status_code == 202
    assert h.outbox.messages() == []


def test_change_password_requires_current(h):
    headers = h.user(A)
    r = h.client.post(
        "/api/v1/auth/password/change",
        headers=headers,
        json={"current_password": "wrong-password-123", "new_password": "a-new-strong-pass-1"},
    )
    assert r.status_code == 401
    r = h.client.post(
        "/api/v1/auth/password/change",
        headers=headers,
        json={"current_password": PASSWORD, "new_password": "a-new-strong-pass-1"},
    )
    assert r.status_code == 200
    assert h.login(A, "a-new-strong-pass-1")["status"] == "ok"


def test_sessions_list_and_revoke_other_session(h):
    h.register(A)
    t1 = h.login(A)["token"]
    t2 = h.login(A)["token"]
    h1, h2 = {"Authorization": f"Bearer {t1}"}, {"Authorization": f"Bearer {t2}"}
    sessions = h.client.get("/api/v1/auth/sessions", headers=h1).json()
    assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
    other = next(s for s in sessions if not s["current"])
    assert h.client.delete(f"/api/v1/auth/sessions/{other['id']}", headers=h1).status_code == 200
    assert h.client.get("/api/v1/me", headers=h2).status_code == 401
    assert h.client.get("/api/v1/me", headers=h1).status_code == 200


def test_logout_all(h):
    h.register(A)
    t1, t2 = h.login(A)["token"], h.login(A)["token"]
    r = h.client.post("/api/v1/auth/logout-all", headers={"Authorization": f"Bearer {t1}"})
    assert r.json()["sessions_revoked"] == 2
    for t in (t1, t2):
        assert h.client.get("/api/v1/me", headers={"Authorization": f"Bearer {t}"}).status_code == 401


def test_session_tokens_stored_only_as_hashes(h):
    token = h.user(A)["Authorization"].split()[1]
    with h.app.state.database.transaction() as s:
        rows = list(s.scalars(select(AuthSession)))
    assert rows and all(token not in (r.token_hash or "") for r in rows)
    assert all(len(r.token_hash) == 64 for r in rows)


def test_idle_session_expires(h):
    from datetime import timedelta

    from max_analytics.models.base import utcnow

    headers = h.user(A)
    with h.app.state.database.transaction() as s:
        for row in s.scalars(select(AuthSession)):
            row.last_seen_at = utcnow() - timedelta(minutes=h.settings.session_idle_minutes + 1)
    assert h.client.get("/api/v1/me", headers=headers).status_code == 401


def test_malformed_auth_headers_rejected(h):
    for value in ["", "Bearer", "Basic abc", "Bearer " + "x" * 300, "Bearer not-a-real-token"]:
        assert h.client.get("/api/v1/me", headers={"Authorization": value}).status_code == 401


# ---- MFA ---------------------------------------------------------------------------------


def _advance(monkeypatch, seconds: float) -> float:
    """Move the auth service's TOTP clock forward; returns the new time."""
    import time

    from max_analytics.services import auth as auth_mod

    t = time.time() + seconds
    monkeypatch.setattr(auth_mod, "_clock", lambda: t)
    return t


def test_mfa_login_requires_code(h, monkeypatch):
    headers = h.user(A)
    totp, codes = h.enable_mfa(headers)
    assert len(codes) == 8

    first = h.login(A)
    assert first["status"] == "mfa_required" and "token" not in first
    r = h.client.post("/api/v1/auth/login/mfa", json={"mfa_token": first["mfa_token"], "code": "000000"})
    assert r.status_code == 401
    # a failed attempt consumes the challenge: the same challenge can't be retried
    r = h.client.post("/api/v1/auth/login/mfa", json={"mfa_token": first["mfa_token"], "code": totp.now()})
    assert r.status_code == 400
    # next time step: a fresh code completes a fresh challenge
    t = _advance(monkeypatch, 30)
    second = h.login(A)
    r = h.client.post("/api/v1/auth/login/mfa", json={"mfa_token": second["mfa_token"], "code": totp.at(t)})
    assert r.status_code == 200 and r.json()["status"] == "ok"
    me = h.client.get("/api/v1/me", headers={"Authorization": f"Bearer {r.json()['token']}"})
    assert me.json()["mfa_enabled"] is True


def test_mfa_recovery_code_works_once(h):
    headers = h.user(A)
    _, codes = h.enable_mfa(headers)
    ch = h.login(A)["mfa_token"]
    r = h.client.post("/api/v1/auth/login/mfa", json={"mfa_token": ch, "recovery_code": codes[0].lower()})
    assert r.status_code == 200
    ch = h.login(A)["mfa_token"]
    r = h.client.post("/api/v1/auth/login/mfa", json={"mfa_token": ch, "recovery_code": codes[0]})
    assert r.status_code == 401


def test_totp_code_cannot_be_replayed(h):
    headers = h.user(A)
    secret = h.client.post("/api/v1/auth/mfa/setup", headers=headers).json()["secret"]
    code = pyotp.TOTP(secret).now()
    assert h.client.post("/api/v1/auth/mfa/enable", headers=headers, json={"code": code}).status_code == 200
    ch = h.login(A)["mfa_token"]
    r = h.client.post("/api/v1/auth/login/mfa", json={"mfa_token": ch, "code": code})
    assert r.status_code == 401  # same code, same time step: refused


def test_mfa_secret_encrypted_at_rest(h):
    headers = h.user(A)
    secret = h.client.post("/api/v1/auth/mfa/setup", headers=headers).json()["secret"]
    with h.app.state.database.transaction() as s:
        user = s.scalar(select(User).where(User.email == A))
    assert user.mfa_secret_enc and secret not in user.mfa_secret_enc
    assert h.app.state.cipher.decrypt(user.mfa_secret_enc) == secret


def test_mfa_disable_needs_password_and_code(h, monkeypatch):
    headers = h.user(A)
    totp, _ = h.enable_mfa(headers)
    r = h.client.post(
        "/api/v1/auth/mfa/disable", headers=headers, json={"password": "wrong-pass-1234", "code": "123456"}
    )
    assert r.status_code == 401
    t = _advance(monkeypatch, 30)  # next time step, so the enable() code is not a replay
    r = h.client.post("/api/v1/auth/mfa/disable", headers=headers, json={"password": PASSWORD, "code": totp.at(t)})
    assert r.status_code == 200
    assert h.login(A)["status"] == "ok"  # no MFA prompt any more
