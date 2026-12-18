"""Authentication: registration, email verification, login (+ TOTP MFA), sessions,
password reset/change and roles.

Design rules:
- Responses never reveal whether an email is registered (registration, reset, login).
- Bearer tokens, email tokens and recovery codes are stored only as SHA-256 hashes.
- TOTP secrets are encrypted at rest; a TOTP code can be used at most once.
- Every security-relevant event is written to the audit log.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import pyotp
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..config import Settings
from ..errors import AppError
from ..models import AuthSession, EmailToken, RecoveryCode, User, UserSettings
from ..models.auth import ROLES
from ..models.base import utcnow
from ..security import passwords
from ..security.crypto import FieldCipher
from ..security.tokens import hash_token, new_recovery_code, new_token, normalize_recovery_code
from . import audit
from .audit import RequestMeta
from .email import Mailer, OutgoingEmail

_EMAIL_RE = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,189}\.[^\s@]{2,63}$")

VERIFY_TTL = timedelta(hours=24)
RESET_TTL = timedelta(minutes=30)
MFA_LOGIN_TTL = timedelta(minutes=5)
RECOVERY_CODE_COUNT = 8


def _clock() -> float:
    """Wall clock for TOTP checks (module-level so tests can move time forward)."""
    return time.time()


def normalize_email(email: str) -> str:
    e = email.strip().lower()
    if len(e) > 254 or not _EMAIL_RE.match(e):
        raise AppError(422, "invalid_email", "email address is not valid")
    return e


@dataclass(frozen=True)
class LoginResult:
    session_token: str | None = None
    mfa_token: str | None = None
    expires_at: datetime | None = None


class AuthService:
    def __init__(self, db: Session, settings: Settings, cipher: FieldCipher, mailer: Mailer) -> None:
        self.db = db
        self.s = settings
        self.cipher = cipher
        self.mailer = mailer

    # ---- one-time tokens -------------------------------------------------------------
    def _issue_token(self, user: User, purpose: str, ttl: timedelta) -> str:
        # one live token per purpose: issuing a new one invalidates older ones
        self.db.execute(
            update(EmailToken)
            .where(EmailToken.user_id == user.id, EmailToken.purpose == purpose, EmailToken.used_at.is_(None))
            .values(used_at=utcnow())
        )
        token = new_token()
        self.db.add(
            EmailToken(user_id=user.id, purpose=purpose, token_hash=hash_token(token), expires_at=utcnow() + ttl)
        )
        return token

    def _consume_token(self, token: str, purpose: str) -> User:
        row = self.db.scalar(
            select(EmailToken).where(EmailToken.token_hash == hash_token(token), EmailToken.purpose == purpose)
        )
        if row is None or row.used_at is not None or row.expires_at <= utcnow():
            raise AppError(400, "invalid_token", "this link or code is invalid or has expired")
        row.used_at = utcnow()
        user = self.db.get(User, row.user_id)
        if user is None or not user.is_active:
            raise AppError(400, "invalid_token", "this link or code is invalid or has expired")
        return user

    def _send_verification(self, user: User) -> None:
        token = self._issue_token(user, "verify_email", VERIFY_TTL)
        link = f"{self.s.public_base_url}/#/verify?token={token}"
        self.mailer.send(
            OutgoingEmail(
                user.email,
                "Verify your MAX account",
                f"Open this link to verify your email (valid 24 hours):\n\n{link}\n\n"
                "If you did not create a MAX account, ignore this message.",
            )
        )

    # ---- registration & verification ---------------------------------------------------
    def register(self, email: str, password: str, meta: RequestMeta) -> None:
        email = normalize_email(email)
        try:
            passwords.check_policy(password, email)
        except passwords.WeakPassword as e:
            raise AppError(422, "weak_password", str(e)) from e

        existing = self.db.scalar(select(User).where(User.email == email))
        if existing is not None:
            # same response as success; tell the real owner instead of the caller
            self.mailer.send(
                OutgoingEmail(
                    email,
                    "Someone tried to register with your email",
                    "A MAX registration was attempted with this address. If it was you, sign in or reset "
                    "your password instead. Otherwise no action is needed.",
                )
            )
            audit.record(self.db, "user.register_duplicate", user_id=existing.id, meta=meta)
            return

        user = User(email=email, password_hash=passwords.hash_password(password))
        self.db.add(user)
        self.db.flush()
        self.db.add(UserSettings(user_id=user.id))
        audit.record(self.db, "user.registered", user_id=user.id, meta=meta)
        self._send_verification(user)

    def resend_verification(self, email: str, meta: RequestMeta) -> None:
        try:
            email = normalize_email(email)
        except AppError:
            return
        user = self.db.scalar(select(User).where(User.email == email))
        if user is not None and user.email_verified_at is None and user.is_active:
            self._send_verification(user)
            audit.record(self.db, "user.verification_resent", user_id=user.id, meta=meta)

    def verify_email(self, token: str, meta: RequestMeta) -> None:
        user = self._consume_token(token, "verify_email")
        if user.email_verified_at is None:
            user.email_verified_at = utcnow()
        audit.record(self.db, "user.email_verified", user_id=user.id, meta=meta)

    # ---- login -------------------------------------------------------------------------
    def _new_session(self, user: User, meta: RequestMeta) -> LoginResult:
        token = new_token()
        expires = utcnow() + timedelta(hours=self.s.session_absolute_hours)
        self.db.add(
            AuthSession(
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=expires,
                user_agent=(meta.user_agent or "")[:256] or None,
                ip=meta.ip,
            )
        )
        return LoginResult(session_token=token, expires_at=expires)

    def login(self, email: str, password: str, meta: RequestMeta) -> LoginResult:
        invalid = AppError(401, "invalid_credentials", "email or password is incorrect")
        try:
            email = normalize_email(email)
        except AppError:
            passwords.verify_password(passwords.DUMMY_HASH, password)
            raise invalid from None
        user = self.db.scalar(select(User).where(User.email == email))
        if user is None:
            passwords.verify_password(passwords.DUMMY_HASH, password)  # equal timing
            audit.record(self.db, "login.failure", meta=meta, reason="unknown_email")
            raise invalid

        now = utcnow()
        if user.locked_until and user.locked_until > now:
            audit.record(self.db, "login.blocked_locked", user_id=user.id, meta=meta)
            raise AppError(423, "account_locked", "too many failed attempts; try again later")

        if not passwords.verify_password(user.password_hash, password) or not user.is_active:
            user.failed_logins += 1
            if user.failed_logins >= self.s.max_failed_logins:
                user.locked_until = now + timedelta(minutes=self.s.lockout_minutes)
                user.failed_logins = 0
                audit.record(self.db, "user.locked", user_id=user.id, meta=meta)
            audit.record(self.db, "login.failure", user_id=user.id, meta=meta, reason="bad_password")
            raise invalid

        if user.email_verified_at is None:
            raise AppError(403, "email_not_verified", "verify your email before signing in")

        user.failed_logins = 0
        user.locked_until = None
        if passwords.needs_rehash(user.password_hash):
            user.password_hash = passwords.hash_password(password)

        if user.mfa_enabled:
            token = self._issue_token(user, "mfa_login", MFA_LOGIN_TTL)
            audit.record(self.db, "login.mfa_challenge", user_id=user.id, meta=meta)
            return LoginResult(mfa_token=token)

        audit.record(self.db, "login.success", user_id=user.id, meta=meta, mfa=False)
        return self._new_session(user, meta)

    def login_mfa(self, mfa_token: str, code: str | None, recovery_code: str | None, meta: RequestMeta) -> LoginResult:
        user = self._consume_token(mfa_token, "mfa_login")
        if code and self._verify_totp(user, code):
            method = "totp"
        elif recovery_code and self._use_recovery_code(user, recovery_code):
            method = "recovery_code"
        else:
            audit.record(self.db, "login.mfa_failure", user_id=user.id, meta=meta)
            raise AppError(401, "invalid_mfa_code", "the authentication code is incorrect")
        audit.record(self.db, "login.success", user_id=user.id, meta=meta, mfa=True, method=method)
        return self._new_session(user, meta)

    # ---- sessions ----------------------------------------------------------------------
    def authenticate(self, token: str, extend: bool = True) -> tuple[User, AuthSession] | None:
        sess = self.db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
        now = utcnow()
        if sess is None or sess.revoked_at is not None or sess.expires_at <= now:
            return None
        if sess.last_seen_at + timedelta(minutes=self.s.session_idle_minutes) <= now:
            sess.revoked_at = now  # idle timeout
            return None
        user = self.db.get(User, sess.user_id)
        if user is None or not user.is_active:
            return None
        # throttle writes: refresh last_seen at most once a minute
        if extend and now - sess.last_seen_at > timedelta(minutes=1):
            sess.last_seen_at = now
        return user, sess

    def logout(self, sess: AuthSession, meta: RequestMeta) -> None:
        sess.revoked_at = utcnow()
        audit.record(self.db, "logout", user_id=sess.user_id, meta=meta)

    def revoke_all_sessions(self, user: User, meta: RequestMeta, reason: str) -> int:
        result = self.db.execute(
            update(AuthSession)
            .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=utcnow())
        )
        audit.record(self.db, "sessions.revoked_all", user_id=user.id, meta=meta, reason=reason)
        return result.rowcount or 0

    # ---- passwords ---------------------------------------------------------------------
    def request_password_reset(self, email: str, meta: RequestMeta) -> None:
        try:
            email = normalize_email(email)
        except AppError:
            return
        user = self.db.scalar(select(User).where(User.email == email))
        if user is None or not user.is_active:
            return
        token = self._issue_token(user, "reset_password", RESET_TTL)
        link = f"{self.s.public_base_url}/#/reset?token={token}"
        self.mailer.send(
            OutgoingEmail(
                user.email,
                "Reset your MAX password",
                f"Open this link to choose a new password (valid 30 minutes):\n\n{link}\n\n"
                "If you did not ask for this, ignore this message; your password is unchanged.",
            )
        )
        audit.record(self.db, "password.reset_requested", user_id=user.id, meta=meta)

    def reset_password(self, token: str, new_password: str, meta: RequestMeta) -> None:
        user = self._consume_token(token, "reset_password")
        try:
            passwords.check_policy(new_password, user.email)
        except passwords.WeakPassword as e:
            raise AppError(422, "weak_password", str(e)) from e
        user.password_hash = passwords.hash_password(new_password)
        user.failed_logins = 0
        user.locked_until = None
        audit.record(self.db, "password.reset", user_id=user.id, meta=meta)
        self.revoke_all_sessions(user, meta, reason="password_reset")

    def change_password(self, user: User, current: str, new: str, meta: RequestMeta) -> None:
        if not passwords.verify_password(user.password_hash, current):
            audit.record(self.db, "password.change_failed", user_id=user.id, meta=meta)
            raise AppError(401, "invalid_credentials", "current password is incorrect")
        try:
            passwords.check_policy(new, user.email)
        except passwords.WeakPassword as e:
            raise AppError(422, "weak_password", str(e)) from e
        user.password_hash = passwords.hash_password(new)
        audit.record(self.db, "password.changed", user_id=user.id, meta=meta)

    # ---- MFA (TOTP) --------------------------------------------------------------------
    def _verify_totp(self, user: User, code: str) -> bool:
        if not user.mfa_secret_enc or not code.isdigit() or len(code) != 6:
            return False
        totp = pyotp.TOTP(self.cipher.decrypt(user.mfa_secret_enc))
        current_step = totp.timecode(_dt(_clock()))
        for offset in (0, -1, 1):  # allow one 30 s step of clock drift
            step = current_step + offset
            if totp.generate_otp(step) == code:
                if user.mfa_last_timestep is not None and step <= user.mfa_last_timestep:
                    return False  # replayed code
                user.mfa_last_timestep = step
                return True
        return False

    def _use_recovery_code(self, user: User, code: str) -> bool:
        h = hash_token(normalize_recovery_code(code))
        row = self.db.scalar(
            select(RecoveryCode).where(
                RecoveryCode.user_id == user.id, RecoveryCode.code_hash == h, RecoveryCode.used_at.is_(None)
            )
        )
        if row is None:
            return False
        row.used_at = utcnow()
        return True

    def mfa_setup(self, user: User, meta: RequestMeta) -> tuple[str, str]:
        if user.mfa_enabled:
            raise AppError(409, "mfa_already_enabled", "two-factor authentication is already on")
        secret = pyotp.random_base32()
        user.mfa_secret_enc = self.cipher.encrypt(secret)
        user.mfa_last_timestep = None
        audit.record(self.db, "mfa.setup_started", user_id=user.id, meta=meta)
        uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="MAX")
        return secret, uri

    def mfa_enable(self, user: User, code: str, meta: RequestMeta) -> list[str]:
        if user.mfa_enabled:
            raise AppError(409, "mfa_already_enabled", "two-factor authentication is already on")
        if not user.mfa_secret_enc or not self._verify_totp(user, code):
            raise AppError(400, "invalid_mfa_code", "the authentication code is incorrect")
        user.mfa_enabled = True
        self.db.query(RecoveryCode).filter(RecoveryCode.user_id == user.id).delete()
        codes = [new_recovery_code() for _ in range(RECOVERY_CODE_COUNT)]
        for c in codes:
            self.db.add(RecoveryCode(user_id=user.id, code_hash=hash_token(c)))
        audit.record(self.db, "mfa.enabled", user_id=user.id, meta=meta)
        return codes

    def mfa_disable(self, user: User, password: str, code: str, meta: RequestMeta) -> None:
        if not user.mfa_enabled:
            raise AppError(409, "mfa_not_enabled", "two-factor authentication is not on")
        if not passwords.verify_password(user.password_hash, password) or not self._verify_totp(user, code):
            audit.record(self.db, "mfa.disable_failed", user_id=user.id, meta=meta)
            raise AppError(401, "invalid_credentials", "password or authentication code is incorrect")
        user.mfa_enabled = False
        user.mfa_secret_enc = None
        user.mfa_last_timestep = None
        self.db.query(RecoveryCode).filter(RecoveryCode.user_id == user.id).delete()
        audit.record(self.db, "mfa.disabled", user_id=user.id, meta=meta)

    # ---- roles -------------------------------------------------------------------------
    def set_role(self, actor: User, target_id: str, role: str, meta: RequestMeta) -> User:
        if role not in ROLES:
            raise AppError(422, "invalid_role", f"role must be one of {', '.join(ROLES)}")
        target = self.db.get(User, target_id)
        if target is None:
            raise AppError(404, "not_found", "user not found")
        if target.id == actor.id and role != "admin":
            raise AppError(409, "cannot_demote_self", "an admin cannot remove their own admin role")
        old = target.role
        target.role = role
        audit.record(self.db, "user.role_changed", user_id=target.id, actor_id=actor.id, meta=meta, old=old, new=role)
        return target


def _dt(ts: float) -> datetime:
    from datetime import UTC

    return datetime.fromtimestamp(ts, UTC)
