"""Admin-only endpoints: user list, role changes, audit log (read-only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...deps import get_auth, get_db, get_meta, require_admin
from ...models import AuditLog, User
from ...services.audit import RequestMeta
from ...services.auth import AuthService
from .me import user_view

router = APIRouter(prefix="/admin", tags=["admin"])


class RoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str


@router.get("/users")
def users(_: User = Depends(require_admin), db: Session = Depends(get_db, scope="function")):
    return [user_view(u) for u in db.scalars(select(User).order_by(User.created_at))]


@router.patch("/users/{user_id}/role")
def set_role(
    user_id: str,
    body: RoleIn,
    admin: User = Depends(require_admin),
    auth: AuthService = Depends(get_auth),
    meta: RequestMeta = Depends(get_meta),
):
    return user_view(auth.set_role(admin, user_id, body.role, meta))


@router.get("/audit")
def audit_log(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db, scope="function"),
    limit: int = Query(default=100, ge=1, le=1000),
    before_id: int | None = Query(default=None, ge=1),
    event: str | None = Query(default=None, max_length=64),
    user_id: str | None = Query(default=None, max_length=32),
):
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if before_id:
        q = q.where(AuditLog.id < before_id)
    if event:
        q = q.where(AuditLog.event == event)
    if user_id:
        q = q.where(AuditLog.user_id == user_id)
    return [
        {
            "id": r.id,
            "at": r.at.isoformat(),
            "event": r.event,
            "user_id": r.user_id,
            "actor_id": r.actor_id,
            "ip": r.ip,
            "request_id": r.request_id,
            "details": r.details,
        }
        for r in db.scalars(q)
    ]
