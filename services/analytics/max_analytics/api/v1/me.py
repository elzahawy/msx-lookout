"""The signed-in user's own profile, settings, watchlist and alerts."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ...deps import get_db, get_meta, get_user
from ...errors import AppError
from ...market.views import iso, num
from ...models import PriceAlert, User, UserSettings, WatchlistItem
from ...services.audit import RequestMeta
from ...services.user_data import UserDataService, normalize_symbol

router = APIRouter(prefix="/me", tags=["me"])


def svc(
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(get_user),
    meta: RequestMeta = Depends(get_meta),
):
    return UserDataService(db, user, meta)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WatchIn(Strict):
    symbol: str = Field(max_length=40)
    note: str | None = Field(default=None, max_length=500)


class AlertIn(Strict):
    symbol: str = Field(max_length=40)
    condition: str = Field(max_length=8)
    threshold: str = Field(max_length=32)  # decimal as string: no float rounding


class SettingsIn(Strict):
    display_name: str | None = Field(default=None, max_length=60)
    base_currency: str | None = Field(default=None, max_length=3)
    timezone: str | None = Field(default=None, max_length=64)
    email_notifications: bool | None = None
    speak_aloud: bool | None = None


def user_view(u: User) -> dict:
    return {
        "id": u.id,
        "email": u.email,
        "role": u.role,
        "email_verified": u.email_verified_at is not None,
        "mfa_enabled": u.mfa_enabled,
        "created_at": u.created_at.isoformat(),
    }


def watch_view(w: WatchlistItem) -> dict:
    return {"id": w.id, "symbol": w.symbol, "note": w.note, "created_at": w.created_at.isoformat()}


def alert_view(a: PriceAlert) -> dict:
    return {
        "id": a.id,
        "symbol": a.symbol,
        "condition": a.condition,
        "threshold": num(a.threshold),
        "active": a.active,
        "created_at": iso(a.created_at),
        "fired_at": iso(a.fired_at),
        "fired_price": num(a.fired_price),
        "fired_price_at": iso(a.fired_price_at),
        "checked_at": iso(a.checked_at),
        "problem": a.problem,
    }


def settings_view(s: UserSettings, request: Request) -> dict:
    return {
        "display_name": s.display_name,
        "base_currency": s.base_currency,
        "timezone": s.timezone,
        "email_notifications": s.email_notifications,
        "speak_aloud": s.speak_aloud,
        # false: emails are only saved as files on this PC
        "email_ready": request.app.state.settings.email_backend == "smtp",
    }


@router.get("")
def me(user: User = Depends(get_user)):
    return user_view(user)


@router.get("/settings")
def get_settings(request: Request, s: UserDataService = Depends(svc)):
    return settings_view(s.get_settings(), request)


@router.patch("/settings")
def patch_settings(body: SettingsIn, request: Request, s: UserDataService = Depends(svc)):
    return settings_view(s.update_settings(body.model_dump(exclude_unset=True)), request)


@router.get("/watchlist")
def list_watch(s: UserDataService = Depends(svc)):
    return [watch_view(w) for w in s.list_watchlist()]


@router.post("/watchlist", status_code=201)
def add_watch(body: WatchIn, s: UserDataService = Depends(svc)):
    return watch_view(s.add_watchlist(body.symbol, body.note))


@router.delete("/watchlist/{item_id}")
def remove_watch(item_id: str, s: UserDataService = Depends(svc)):
    s.remove_watchlist(item_id)
    return {"status": "removed"}


@router.get("/alerts")
def list_alerts(s: UserDataService = Depends(svc)):
    return [alert_view(a) for a in s.list_alerts()]


@router.post("/alerts", status_code=201)
def add_alert(body: AlertIn, request: Request, s: UserDataService = Depends(svc)):
    market = request.app.state.market
    inst = market.instrument(s.db, normalize_symbol(body.symbol))
    if reason := market.source_problem(inst.provider):
        # an alert that can never fire would only give false confidence
        raise AppError(409, "no_prices", f"MAX has no prices for {inst.name}, so it can't watch it: {reason}")
    return alert_view(s.add_alert(body.symbol, body.condition, body.threshold))


@router.delete("/alerts/{alert_id}")
def remove_alert(alert_id: str, s: UserDataService = Depends(svc)):
    s.remove_alert(alert_id)
    return {"status": "removed"}
