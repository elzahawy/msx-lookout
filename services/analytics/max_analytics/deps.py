"""FastAPI dependencies: DB session per request, auth, roles, rate limits."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from .config import Settings
from .errors import AppError
from .models import AuthSession, User
from .services.audit import RequestMeta
from .services.auth import AuthService


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    """One session per request. Always use it as Depends(get_db, scope="function"): that commits
    before the answer is sent, so "done" really means saved.

    Commits on success AND on expected AppErrors: a rejected login must still persist its
    failed-attempt counter and audit row. Rolls back on anything unexpected.
    """
    db = request.app.state.database.session()
    try:
        yield db
        db.commit()
    except AppError:
        db.commit()
        raise
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def get_meta(request: Request) -> RequestMeta:
    return RequestMeta(ip=client_ip(request), user_agent=request.headers.get("user-agent"))


def get_auth(request: Request, db: Session = Depends(get_db, scope="function")) -> AuthService:
    st = request.app.state
    return AuthService(db, st.settings, st.cipher, st.mailer)


@dataclass(frozen=True)
class Principal:
    user: User
    session: AuthSession


def get_principal(request: Request, auth: AuthService = Depends(get_auth)) -> Principal:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 200:
        raise AppError(401, "unauthorized", "sign in required")
    # automatic polling by an open page must not keep the session alive
    background = request.headers.get("x-max-background") == "1"
    found = auth.authenticate(token.strip(), extend=not background)
    if found is None:
        raise AppError(401, "unauthorized", "session expired or invalid; sign in again")
    return Principal(*found)


def get_user(principal: Principal = Depends(get_principal)) -> User:
    return principal.user


def require_admin(user: User = Depends(get_user)) -> User:
    if user.role != "admin":
        raise AppError(403, "forbidden", "admin role required")
    return user


def rate_limit(scope: str) -> Callable[[Request], None]:
    """Per-IP limit for sensitive endpoints (login, registration, resets)."""

    def _dep(request: Request) -> None:
        s: Settings = request.app.state.settings
        allowed, retry = request.app.state.rate_limiter.hit(
            f"{scope}:{client_ip(request)}", s.rate_limit_auth_per_minute
        )
        if not allowed:
            raise AppError(429, "rate_limited", f"too many requests; retry in {int(retry) + 1} s")

    return _dep
