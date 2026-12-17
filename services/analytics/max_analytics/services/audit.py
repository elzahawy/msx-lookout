"""Audit logging. Append-only; details are scrubbed of anything secret-looking."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..logging_setup import request_id_var
from ..models import AuditLog

_SENSITIVE = ("password", "token", "secret", "code", "key", "authorization")


@dataclass(frozen=True)
class RequestMeta:
    ip: str | None = None
    user_agent: str | None = None


def _scrub(details: dict) -> dict:
    out: dict = {}
    for k, v in details.items():
        if any(s in k.lower() for s in _SENSITIVE):
            out[k] = "[REDACTED]"
        elif isinstance(v, dict):
            out[k] = _scrub(v)
        elif isinstance(v, str | int | float | bool) or v is None:
            out[k] = v if not isinstance(v, str) else v[:500]
        else:
            out[k] = str(v)[:500]
    return out


def record(
    db: Session,
    event: str,
    *,
    user_id: str | None = None,
    actor_id: str | None = None,
    meta: RequestMeta | None = None,
    **details: object,
) -> None:
    db.add(
        AuditLog(
            event=event,
            user_id=user_id,
            actor_id=actor_id if actor_id is not None else user_id,
            ip=meta.ip if meta else None,
            request_id=request_id_var.get(),
            details=_scrub(dict(details)),
        )
    )
