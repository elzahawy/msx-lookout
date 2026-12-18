"""Checks price alerts against real prices, and records what happened.

When an alert fires
- "above" fires once the price is at or above the threshold, "below" at or below it.
- Only prices from after the alert was created count. A bar that was already running then
  counts with its closing price only, since its high or low may be older than the alert.
- Finished bars are checked as well as the current bid/ask, so a level reached between two
  checks, or while MAX was switched off, is still noticed once the prices are downloaded.
- An alert fires once. Stored prices that are out of date are reported on the alert.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..market.service import MarketDataService
from ..market.sessions import SESSIONS, bar_end
from ..models import Candle, Instrument, Notification, PriceAlert, Quote, User, UserSettings
from .email import Mailer, OutgoingEmail

log = logging.getLogger("max_analytics.alerts")

KEEP = 500  # notifications per user


def find_hit(
    alert: PriceAlert, inst: Instrument, timeframe: str, bars: Sequence[Candle], quote: Quote | None
) -> tuple[Decimal, datetime] | None:
    """(price, when) of the first time the level was reached, or None. Bars oldest first."""
    above, level = alert.condition == "above", alert.threshold

    def reached(price: Decimal) -> bool:
        return price >= level if above else price <= level

    for c in bars:
        end = bar_end(SESSIONS[inst.session], timeframe, c.ts)
        if end <= alert.created_at:
            continue
        price = c.close if c.ts < alert.created_at else (c.high if above else c.low)
        if reached(price):
            return price, end
    if quote and quote.received_at >= alert.created_at:
        # the side a trade would really get, so a wide spread can't trigger the alert
        price = quote.bid if above else quote.ask
        if reached(price):
            return price, quote.received_at
    return None


def _tidy(price: Decimal) -> str:
    return f"{price.normalize():,f}"  # 46169.93000000 -> 46,169.93


def add_notification(db: Session, note: Notification) -> None:
    db.add(note)
    db.flush()
    old = (
        select(Notification.id)
        .where(Notification.user_id == note.user_id)
        .order_by(Notification.created_at.desc())
        .offset(KEEP)
    )
    db.execute(delete(Notification).where(Notification.id.in_(old)))


class AlertWatcher:
    def __init__(self, market: MarketDataService, mailer: Mailer, interval_seconds: float) -> None:
        self.market = market
        self.mailer = mailer
        self.interval = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="alert-watcher", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while True:
            try:
                self.run_once()
            except Exception:  # noqa: BLE001 - the watcher must survive, e.g. a locked database
                log.exception("alert check failed")
            if self._stop.wait(self.interval):
                return

    def run_once(self) -> int:
        """Check every active alert; returns how many fired."""
        with self.market.database.transaction() as db:
            alerts = list(
                db.scalars(
                    select(PriceAlert)
                    .join(User, User.id == PriceAlert.user_id)
                    .where(PriceAlert.active, User.is_active)
                )
            )
        groups: dict[str, list[PriceAlert]] = defaultdict(list)
        for a in alerts:
            groups[a.symbol].append(a)
        fired = 0
        for symbol, group in groups.items():
            if self._stop.is_set():
                break
            try:
                fired += self._check(symbol, group)
            except Exception:  # noqa: BLE001 - one broken instrument must not stop the others
                log.exception("alert check failed", extra={"symbol": symbol})
                self._mark(group, "MAX could not check this alert; it will try again")
        return fired

    def _mark(self, group: list[PriceAlert], problem: str | None) -> None:
        with self.market.database.transaction() as db:
            db.execute(
                update(PriceAlert)
                .where(PriceAlert.id.in_([a.id for a in group]))
                .values(checked_at=self.market.now(), problem=problem and problem[:300])
            )

    def _check(self, symbol: str, group: list[PriceAlert]) -> int:
        m = self.market
        with m.database.transaction() as db:
            inst = db.scalar(select(Instrument).where(Instrument.symbol == symbol, Instrument.active))
        if inst is None:
            self._mark(group, "MAX has no prices for this symbol")
            return 0
        tf = "1h" if "1h" in m.providers[inst.provider].timeframes else "1d"
        problem = m.refresh(symbol, tf)
        quote, quote_problem = m.quote(symbol)
        with m.database.transaction() as db:
            bars = m.candles(db, inst, tf, 5000, min(a.created_at for a in group))
            fresh = m.freshness(db, inst, tf)
        # a working bid/ask is enough to watch the price
        self._mark(group, None if quote else (fresh.warning or problem or quote_problem))
        fired = 0
        for alert in group:
            if hit := find_hit(alert, inst, tf, bars, quote):
                fired += self._fire(alert, inst, *hit)
        return fired

    def _fire(self, alert: PriceAlert, inst: Instrument, price: Decimal, at: datetime) -> bool:
        level, shown = _tidy(alert.threshold), _tidy(price)
        title = f"{inst.name} is {alert.condition} {level} {inst.currency}"
        body = f"Price {shown} {inst.currency} at {at:%Y-%m-%d %H:%M} UTC. Source: {inst.provider}."
        if inst.asset_class == "simulated":
            title, body = f"SIMULATED: {title}"[:160], f"{body} This is a made-up price."
        with self.market.database.transaction() as db:
            # claims the alert: if it was deleted or already fired, nothing happens
            claimed = db.execute(
                update(PriceAlert)
                .where(PriceAlert.id == alert.id, PriceAlert.active)
                .values(active=False, fired_at=self.market.now(), fired_price=price, fired_price_at=at, problem=None)
            )
            if claimed.rowcount != 1:  # type: ignore[attr-defined]
                return False
            note = Notification(
                user_id=alert.user_id,
                kind="price_alert",
                dedupe_key=alert.id,
                symbol=inst.symbol,
                title=title[:160],
                body=body,
                price=price,
                event_at=at,
            )
            add_notification(db, note)
            user = db.get(User, alert.user_id)
            settings = db.get(UserSettings, alert.user_id)
            to = user.email if user and settings and settings.email_notifications else None
        if to:
            self._email(to, note.id, title, body)
        return True

    def _email(self, to: str, note_id: str, title: str, body: str) -> None:
        try:
            self.mailer.send(OutgoingEmail(to, f"MAX alert: {title}", f"{body}\n\nThis alert won't fire again."))
        except Exception as e:  # noqa: BLE001 - the alert itself has been stored already
            log.warning("alert email failed", extra={"error_type": type(e).__name__})
            with self.market.database.transaction() as db:
                db.execute(
                    update(Notification)
                    .where(Notification.id == note_id)
                    .values(body=f"{body} The email could not be sent.")
                )
