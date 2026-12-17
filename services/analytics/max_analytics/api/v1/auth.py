"""Authentication endpoints."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ...deps import Principal, get_auth, get_meta, get_principal, rate_limit
from ...errors import AppError
from ...models import AuthSession
from ...services.audit import RequestMeta
from ...services.auth import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Credentials(Strict):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class EmailOnly(Strict):
    email: str = Field(max_length=254)


class TokenOnly(Strict):
    token: str = Field(min_length=10, max_length=200)


class MfaLogin(Strict):
    mfa_token: str = Field(min_length=10, max_length=200)
    code: str | None = Field(default=None, max_length=6)
    recovery_code: str | None = Field(default=None, max_length=16)


class PasswordReset(Strict):
    token: str = Field(min_length=10, max_length=200)
    new_password: str = Field(max_length=256)


class PasswordChange(Strict):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class CodeOnly(Strict):
    code: str = Field(min_length=6, max_length=6)


class MfaDisable(Strict):
    password: str = Field(max_length=256)
    code: str = Field(min_length=6, max_length=6)


ACCEPTED = {"status": "accepted", "message": "if the details are valid, an email is on its way"}


@router.post("/register", status_code=202, dependencies=[Depends(rate_limit("register"))])
def register(body: Credentials, auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)):
    auth.register(body.email, body.password, meta)
    return ACCEPTED


@router.post("/verify-email", dependencies=[Depends(rate_limit("verify"))])
def verify_email(body: TokenOnly, auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)):
    auth.verify_email(body.token, meta)
    return {"status": "verified"}


@router.post("/resend-verification", status_code=202, dependencies=[Depends(rate_limit("resend"))])
def resend(body: EmailOnly, auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)):
    auth.resend_verification(body.email, meta)
    return ACCEPTED


def _login_body(result) -> dict:
    if result.mfa_token:
        return {"status": "mfa_required", "mfa_token": result.mfa_token}
    return {"status": "ok", "token": result.session_token, "expires_at": result.expires_at.isoformat()}


@router.post("/login", dependencies=[Depends(rate_limit("login"))])
def login(body: Credentials, auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)):
    return _login_body(auth.login(body.email, body.password, meta))


@router.post("/login/mfa", dependencies=[Depends(rate_limit("login"))])
def login_mfa(body: MfaLogin, auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)):
    if not body.code and not body.recovery_code:
        raise AppError(422, "invalid_input", "send an authenticator code or a recovery code")
    return _login_body(auth.login_mfa(body.mfa_token, body.code, body.recovery_code, meta))


@router.post("/logout")
def logout(
    p: Principal = Depends(get_principal), auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)
):
    auth.logout(p.session, meta)
    return {"status": "signed_out"}


@router.post("/logout-all")
def logout_all(
    p: Principal = Depends(get_principal), auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)
):
    n = auth.revoke_all_sessions(p.user, meta, reason="user_request")
    return {"status": "signed_out", "sessions_revoked": n}


@router.get("/sessions")
def sessions(p: Principal = Depends(get_principal), auth: AuthService = Depends(get_auth)):
    rows = auth.db.scalars(
        select(AuthSession)
        .where(AuthSession.user_id == p.user.id, AuthSession.revoked_at.is_(None))
        .order_by(AuthSession.created_at.desc())
    )
    return [_session_view(s, current=s.id == p.session.id) for s in rows]


def _session_view(s: AuthSession, current: bool) -> dict:
    def iso(d: datetime | None) -> str | None:
        return d.isoformat() if d else None

    return {
        "id": s.id,
        "current": current,
        "created_at": iso(s.created_at),
        "last_seen_at": iso(s.last_seen_at),
        "expires_at": iso(s.expires_at),
        "user_agent": s.user_agent,
        "ip": s.ip,
    }


@router.delete("/sessions/{session_id}")
def revoke_session(
    session_id: str,
    p: Principal = Depends(get_principal),
    auth: AuthService = Depends(get_auth),
    meta: RequestMeta = Depends(get_meta),
):
    s = auth.db.scalar(select(AuthSession).where(AuthSession.id == session_id, AuthSession.user_id == p.user.id))
    if s is None or s.revoked_at is not None:
        raise AppError(404, "not_found", "session not found")
    auth.logout(s, meta)
    return {"status": "revoked"}


@router.post("/password/forgot", status_code=202, dependencies=[Depends(rate_limit("forgot"))])
def forgot(body: EmailOnly, auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)):
    auth.request_password_reset(body.email, meta)
    return ACCEPTED


@router.post("/password/reset", dependencies=[Depends(rate_limit("reset"))])
def reset(body: PasswordReset, auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)):
    auth.reset_password(body.token, body.new_password, meta)
    return {"status": "password_reset", "message": "sign in with your new password"}


@router.post("/password/change", dependencies=[Depends(rate_limit("change"))])
def change(
    body: PasswordChange,
    p: Principal = Depends(get_principal),
    auth: AuthService = Depends(get_auth),
    meta: RequestMeta = Depends(get_meta),
):
    auth.change_password(p.user, body.current_password, body.new_password, meta)
    return {"status": "password_changed"}


@router.post("/mfa/setup")
def mfa_setup(
    p: Principal = Depends(get_principal), auth: AuthService = Depends(get_auth), meta: RequestMeta = Depends(get_meta)
):
    secret, uri = auth.mfa_setup(p.user, meta)
    return {"secret": secret, "otpauth_uri": uri, "next": "confirm with POST /auth/mfa/enable {code}"}


@router.post("/mfa/enable", dependencies=[Depends(rate_limit("mfa"))])
def mfa_enable(
    body: CodeOnly,
    p: Principal = Depends(get_principal),
    auth: AuthService = Depends(get_auth),
    meta: RequestMeta = Depends(get_meta),
):
    codes = auth.mfa_enable(p.user, body.code, meta)
    return {"status": "mfa_enabled", "recovery_codes": codes, "warning": "store these codes now; shown once"}


@router.post("/mfa/disable", dependencies=[Depends(rate_limit("mfa"))])
def mfa_disable(
    body: MfaDisable,
    p: Principal = Depends(get_principal),
    auth: AuthService = Depends(get_auth),
    meta: RequestMeta = Depends(get_meta),
):
    auth.mfa_disable(p.user, body.password, body.code, meta)
    return {"status": "mfa_disabled"}
