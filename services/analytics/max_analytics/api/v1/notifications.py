"""Notifications, and alerts sent in by TradingView.

TradingView doesn't sign its requests, so the secret part of the address is the only proof of
who sent one. Anyone who has the address can send made-up alerts, and for that reason these are
only shown to the user, labelled as coming from TradingView. MAX never calculates with them.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...deps import get_db, get_meta, get_user
from ...errors import AppError
from ...market.views import iso, num
from ...models import Notification, User, WebhookKey
from ...models.base import utcnow
from ...services import audit
from ...services.alerts import add_notification
from ...services.audit import RequestMeta

router = APIRouter(tags=["notifications"])

HOOK_PATH = "/api/v1/webhooks/tradingview/"
MAX_BODY = 4096
WINDOW = timedelta(minutes=5)  # older messages are refused, so a captured one can't be reused later
PER_MINUTE = 60


def notification_view(n: Notification) -> dict:
    return {
        "id": n.id,
        "kind": n.kind,
        "symbol": n.symbol,
        "title": n.title,
        "body": n.body,
        "price": num(n.price),
        "event_at": iso(n.event_at),
        "created_at": iso(n.created_at),
        "read": n.read_at is not None,
    }


@router.get("/me/notifications")
def list_notifications(
    limit: int = Query(default=50, ge=1, le=500),
    user: User = Depends(get_user),
    db: Session = Depends(get_db, scope="function"),
):
    mine = Notification.user_id == user.id
    unread = db.scalar(select(func.count()).select_from(Notification).where(mine, Notification.read_at.is_(None)))
    rows = db.scalars(select(Notification).where(mine).order_by(Notification.created_at.desc()).limit(limit))
    return {"unread": unread or 0, "items": [notification_view(n) for n in rows]}


@router.post("/me/notifications/read")
def mark_read(user: User = Depends(get_user), db: Session = Depends(get_db, scope="function")):
    db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=utcnow())
    )
    return {"status": "ok"}


# ---- the user's TradingView address ------------------------------------------------------
def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


@router.get("/me/tradingview-webhook")
def webhook_status(request: Request, user: User = Depends(get_user), db: Session = Depends(get_db, scope="function")):
    key = db.get(WebhookKey, user.id)
    return {
        "exists": key is not None,
        "created_at": iso(key.created_at) if key else None,
        "last_used_at": iso(key.last_used_at) if key else None,
        "public": bool(request.app.state.settings.webhook_public_url),
    }


@router.post("/me/tradingview-webhook", status_code=201)
def create_webhook(
    request: Request,
    user: User = Depends(get_user),
    meta: RequestMeta = Depends(get_meta),
    db: Session = Depends(get_db, scope="function"),
):
    """Create the address, or replace it; the old one stops working. It is shown only here."""
    secret = secrets.token_urlsafe(32)
    if old := db.get(WebhookKey, user.id):
        db.delete(old)
        db.flush()
    db.add(WebhookKey(user_id=user.id, secret_hash=_hash(secret)))
    audit.record(db, "webhook.created", user_id=user.id, meta=meta)
    base = request.app.state.settings.webhook_public_url
    return {"path": HOOK_PATH + secret, "url": base.rstrip("/") + HOOK_PATH + secret if base else None}


@router.delete("/me/tradingview-webhook")
def delete_webhook(
    user: User = Depends(get_user),
    meta: RequestMeta = Depends(get_meta),
    db: Session = Depends(get_db, scope="function"),
):
    if key := db.get(WebhookKey, user.id):
        db.delete(key)
        audit.record(db, "webhook.removed", user_id=user.id, meta=meta)
    return {"status": "removed"}


# ---- receiving ---------------------------------------------------------------------------
async def _small_body(request: Request) -> bytes:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise AppError(413, "payload_too_large", "alert message too large")
    return body


def _bad(why: str) -> AppError:
    return AppError(422, "invalid_alert", why)


def _text(data: dict, name: str, limit: int) -> str | None:
    value = data.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str | int | float):
        raise _bad(f"{name} must be text")
    clean = "".join(ch if ch.isprintable() else " " for ch in str(value)).strip()
    return clean[:limit] or None


def _price(data: dict) -> Decimal | None:
    raw = _text(data, "price", 40)
    if raw is None:
        return None
    try:
        price = Decimal(raw)
    except InvalidOperation as e:
        raise _bad("price must be a number") from e
    if not price.is_finite() or abs(price) > Decimal("1e15") or len(format(price, "f")) > 60:
        raise _bad("price must be a number")
    return price


def _time(data: dict, now: datetime) -> datetime:
    try:
        at = datetime.fromisoformat(_text(data, "time", 40) or "")
    except ValueError as e:
        raise _bad('time is missing or unreadable; keep "time": "{{timenow}}" in the message') from e
    at = at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)
    if abs(now - at) > WINDOW:
        raise AppError(409, "alert_too_old", "the alert's time is more than 5 minutes away from now")
    return at


@router.post("/webhooks/tradingview/{secret}")
def receive(
    secret: str, request: Request, raw: bytes = Depends(_small_body), db: Session = Depends(get_db, scope="function")
):
    key = db.scalar(
        select(WebhookKey)
        .join(User, User.id == WebhookKey.user_id)
        .where(WebhookKey.secret_hash == _hash(secret), User.is_active)
    )
    if key is None:
        raise AppError(404, "not_found", "Not Found")
    allowed, _ = request.app.state.rate_limiter.hit(f"webhook:{key.user_id}", PER_MINUTE)
    if not allowed:
        raise AppError(429, "rate_limited", "too many alerts")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as e:
        raise _bad("the message must be JSON; copy it from the MAX tab") from e
    if not isinstance(data, dict):
        raise _bad("the message must be a JSON object")
    now = utcnow()
    at = _time(data, now)
    price, symbol = _price(data), _text(data, "symbol", 60)
    interval, message = _text(data, "interval", 10), _text(data, "message", 500)
    key.last_used_at = now
    parts = [message, f"Price {num(price)}." if price is not None else None, interval and f"Chart interval {interval}."]
    note = Notification(
        user_id=key.user_id,
        kind="tradingview",
        dedupe_key=hashlib.sha256(raw).hexdigest(),
        symbol=symbol,
        title=f"TradingView: {symbol or 'alert'}",
        body=" ".join(p for p in parts if p) or "No details were sent.",
        price=price,
        event_at=at,
    )
    try:
        with db.begin_nested():  # a repeat must not undo the rest of the request
            add_notification(db, note)
    except IntegrityError:
        return {"status": "duplicate"}
    return {"status": "stored"}
