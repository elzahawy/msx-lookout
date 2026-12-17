"""Background price updates. One thread; one failure never stops the rest."""

from __future__ import annotations

import logging
import threading
import time

from sqlalchemy import select

from ..models import Instrument
from .announcements import ingest_announcements
from .service import MarketDataService

log = logging.getLogger("max_analytics.scheduler")

ANNOUNCEMENTS_EVERY = 3600.0
INTRADAY_SOURCES = {"binance"}  # no key and generous limits; others update daily bars only


class MarketScheduler:
    def __init__(self, market: MarketDataService, interval_seconds: float) -> None:
        self.market = market
        self.interval = interval_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._announced_at: float | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="market-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while True:
            self.run_once()
            if self._stop.wait(self.interval):
                return

    def run_once(self) -> int:
        """Update everything that is due; returns how many series were checked."""
        checked = 0
        with self.market.database.transaction() as db:
            instruments = list(db.scalars(select(Instrument).where(Instrument.active).order_by(Instrument.symbol)))
        for inst in instruments:
            for tf in ("1d", "1h") if inst.provider in INTRADAY_SOURCES else ("1d",):
                if self._stop.is_set():
                    return checked
                if self.market.source_problem(inst.provider):
                    continue
                try:
                    self.market.refresh(inst.symbol, tf)
                    checked += 1
                except Exception:  # noqa: BLE001 - keep updating the other instruments
                    log.exception("scheduled update failed", extra={"symbol": inst.symbol, "timeframe": tf})
        now = time.monotonic()
        if self._announced_at is None or now - self._announced_at >= ANNOUNCEMENTS_EVERY:
            self._announced_at = now
            try:
                ingest_announcements(self.market.database)
            except Exception:  # noqa: BLE001
                log.exception("announcement update failed")
        return checked
