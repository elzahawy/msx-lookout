"""Per-user data access. Every query filters on the caller's user id, so one user can
never read or change another user's rows. A row that exists but belongs to someone
else is reported exactly like a row that does not exist (404), so ids can't be probed.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..errors import AppError
from ..models import PriceAlert, User, UserSettings, WatchlistItem
from . import audit
from .audit import RequestMeta

SYMBOL_RE = re.compile(r"^[A-Z0-9]{1,12}:[A-Z0-9._/-]{1,24}$")
MAX_WATCHLIST = 200
MAX_ALERTS = 200


def normalize_symbol(symbol: str) -> str:
    s = symbol.strip().upper()
    if not SYMBOL_RE.match(s):
        raise AppError(422, "invalid_symbol", "symbol must look like EXCHANGE:TICKER, e.g. MSX:BKMB")
    return s


def positive_decimal(value: str | float | int, what: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError) as e:
        raise AppError(422, "invalid_number", f"{what} must be a number") from e
    if not d.is_finite() or d <= 0 or d > Decimal("1e12"):
        raise AppError(422, "invalid_number", f"{what} must be a positive number")
    return d


class UserDataService:
    def __init__(self, db: Session, user: User, meta: RequestMeta) -> None:
        self.db = db
        self.user = user
        self.meta = meta

    # ---- watchlist ---------------------------------------------------------------------
    def list_watchlist(self) -> list[WatchlistItem]:
        return list(
            self.db.scalars(
                select(WatchlistItem).where(WatchlistItem.user_id == self.user.id).order_by(WatchlistItem.created_at)
            )
        )

    def add_watchlist(self, symbol: str, note: str | None) -> WatchlistItem:
        symbol = normalize_symbol(symbol)
        if len(self.list_watchlist()) >= MAX_WATCHLIST:
            raise AppError(409, "limit_reached", f"a watchlist holds at most {MAX_WATCHLIST} symbols")
        item = WatchlistItem(user_id=self.user.id, symbol=symbol, note=(note or None))
        try:
            with self.db.begin_nested():  # savepoint: a duplicate must not undo the rest of the request
                self.db.add(item)
        except IntegrityError as e:
            raise AppError(409, "already_exists", f"{symbol} is already on your watchlist") from e
        audit.record(self.db, "watchlist.added", user_id=self.user.id, meta=self.meta, symbol=symbol)
        return item

    def _own_watch(self, item_id: str) -> WatchlistItem:
        item = self.db.scalar(
            select(WatchlistItem).where(WatchlistItem.id == item_id, WatchlistItem.user_id == self.user.id)
        )
        if item is None:
            raise AppError(404, "not_found", "watchlist item not found")
        return item

    def remove_watchlist(self, item_id: str) -> None:
        item = self._own_watch(item_id)
        self.db.delete(item)
        audit.record(self.db, "watchlist.removed", user_id=self.user.id, meta=self.meta, symbol=item.symbol)

    # ---- alerts ------------------------------------------------------------------------
    def list_alerts(self) -> list[PriceAlert]:
        return list(
            self.db.scalars(
                select(PriceAlert).where(PriceAlert.user_id == self.user.id).order_by(PriceAlert.created_at)
            )
        )

    def add_alert(self, symbol: str, condition: str, threshold: str | float) -> PriceAlert:
        symbol = normalize_symbol(symbol)
        if condition not in ("above", "below"):
            raise AppError(422, "invalid_condition", "condition must be 'above' or 'below'")
        if len([a for a in self.list_alerts() if a.active]) >= MAX_ALERTS:
            raise AppError(409, "limit_reached", f"at most {MAX_ALERTS} active alerts")
        alert = PriceAlert(
            user_id=self.user.id, symbol=symbol, condition=condition, threshold=positive_decimal(threshold, "threshold")
        )
        self.db.add(alert)
        self.db.flush()
        audit.record(self.db, "alert.created", user_id=self.user.id, meta=self.meta, symbol=symbol)
        return alert

    def remove_alert(self, alert_id: str) -> None:
        alert = self.db.scalar(select(PriceAlert).where(PriceAlert.id == alert_id, PriceAlert.user_id == self.user.id))
        if alert is None:
            raise AppError(404, "not_found", "alert not found")
        self.db.delete(alert)
        audit.record(self.db, "alert.removed", user_id=self.user.id, meta=self.meta, symbol=alert.symbol)

    # ---- settings ----------------------------------------------------------------------
    def get_settings(self) -> UserSettings:
        row = self.db.get(UserSettings, self.user.id)
        if row is None:
            row = UserSettings(user_id=self.user.id)
            self.db.add(row)
            self.db.flush()
        return row

    def update_settings(self, changes: dict[str, object]) -> UserSettings:
        row = self.get_settings()
        if "display_name" in changes:
            name = str(changes["display_name"] or "").strip()
            if len(name) > 60:
                raise AppError(422, "invalid_input", "display name is too long")
            row.display_name = name or None
        if "base_currency" in changes:
            cur = str(changes["base_currency"]).upper()
            if not re.fullmatch(r"[A-Z]{3}", cur):
                raise AppError(422, "invalid_input", "base currency must be a 3-letter code")
            row.base_currency = cur
        if "timezone" in changes:
            tz = str(changes["timezone"])
            try:
                from zoneinfo import ZoneInfo

                ZoneInfo(tz)
            except Exception as e:  # noqa: BLE001
                raise AppError(422, "invalid_input", "unknown timezone") from e
            row.timezone = tz
        if "email_notifications" in changes:
            row.email_notifications = bool(changes["email_notifications"])
        if "speak_aloud" in changes:
            row.speak_aloud = bool(changes["speak_aloud"])
        audit.record(self.db, "settings.updated", user_id=self.user.id, meta=self.meta, fields=",".join(changes))
        return row
