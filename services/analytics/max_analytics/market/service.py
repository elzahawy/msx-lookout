"""Market-data ingestion and reads.

Ingestion: fetch → drop unfinished bars → validate → normalise time → de-duplicate → store →
check for gaps. Every attempt leaves an IngestionRun row, including failures.

Network calls never happen inside a database transaction, so a slow source can't block
other users. Stored prices survive a source outage; they are returned with a staleness
warning rather than hidden.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from ..db import Database
from ..errors import AppError
from ..models import Candle, IngestionRun, Instrument, Quote
from ..models.base import utcnow
from .providers import Provider, ProviderError
from .sessions import INTRADAY, SESSIONS, TIMEFRAMES, bar_end, expected_bars, floor_ts
from .validation import Bar, invalid_reason, is_spike

log = logging.getLogger("max_analytics.market")

# Don't ask a source for the same series more often than this (a due bar may simply not exist,
# e.g. on a public holiday). After a failure the short wait applies.
RETRY_INTRADAY = timedelta(minutes=1)
RETRY_DAILY = timedelta(minutes=15)
QUOTE_TTL = timedelta(seconds=10)
BREAKER_FAILURES = 3
BREAKER_PAUSE = timedelta(minutes=5)
RECENT = timedelta(hours=24)  # bars received later than this after closing are "historical"
DEFAULT_LOOKBACK = {
    "1m": timedelta(days=1),
    "5m": timedelta(days=5),
    "15m": timedelta(days=14),
    "30m": timedelta(days=30),
    "1h": timedelta(days=60),
    "4h": timedelta(days=200),
    "1d": timedelta(days=730),
    "1w": timedelta(days=365 * 5),
    "1M": timedelta(days=365 * 10),
}
PRICE_FIELDS = ("open", "high", "low", "close", "volume")


@dataclass(frozen=True)
class Freshness:
    status: str  # fresh | stale | no_data
    last_bar: datetime | None
    missed_bars: int
    warning: str | None


class _Breaker:
    """Stops calling a source for a while after repeated failures."""

    def __init__(self) -> None:
        self.failures = 0
        self.open_until: datetime | None = None


class MarketDataService:
    def __init__(
        self, database: Database, providers: dict[str, Provider], clock: Callable[[], datetime] = utcnow
    ) -> None:
        self.database = database
        self.providers = providers
        self.now = clock
        self._breakers: dict[str, _Breaker] = defaultdict(_Breaker)
        self._locks: dict[tuple[str, str], threading.Lock] = defaultdict(threading.Lock)
        self._lock_guard = threading.Lock()

    # ---- lookups -----------------------------------------------------------------------
    def instrument(self, db: Session, symbol: str) -> Instrument:
        inst = db.scalar(select(Instrument).where(Instrument.symbol == symbol.strip().upper()))
        if inst is None:
            raise AppError(404, "unknown_instrument", "no such instrument")
        return inst

    def source_problem(self, name: str) -> str | None:
        """Why a source can't be called right now, or None."""
        if reason := self.providers[name].unavailable_reason:
            return reason
        until = self._breakers[name].open_until
        if until and until > self.now():
            return f"paused until {until:%H:%M} UTC after repeated failures"
        return None

    @staticmethod
    def check_timeframe(timeframe: str) -> None:
        if timeframe not in TIMEFRAMES:
            raise AppError(422, "invalid_timeframe", f"timeframe must be one of {', '.join(TIMEFRAMES)}")

    def fetch_timeframe(self, inst: Instrument, timeframe: str) -> str:
        """The timeframe to download: weekly/monthly are built from daily when the source lacks them."""
        self.check_timeframe(timeframe)
        native = self.providers[inst.provider].timeframes
        if timeframe in native:
            return timeframe
        if timeframe in ("1w", "1M") and "1d" in native:
            return "1d"
        raise AppError(422, "timeframe_not_available", f"{inst.symbol} has no {timeframe} data from its source")

    # ---- ingestion ---------------------------------------------------------------------
    def ingest(
        self, symbol: str, timeframe: str, start: datetime | None = None, end: datetime | None = None
    ) -> IngestionRun:
        with self.database.transaction() as db:
            inst = self.instrument(db, symbol)
            last = self._last_ts(db, inst, timeframe)
            run = self._last_run(db, inst, timeframe)
            # a long catch-up is done in parts; carry on where the previous part ended
            if last and run and (resume := run.details.get("continue_from")):
                last = max(last, datetime.fromisoformat(resume))
        self.check_timeframe(timeframe)
        if timeframe not in self.providers[inst.provider].timeframes:
            raise AppError(422, "timeframe_not_available", f"{inst.symbol} has no {timeframe} data from its source")
        if reason := self.source_problem(inst.provider):
            raise AppError(503, "source_unavailable", f"{self.providers[inst.provider].label}: {reason}")
        with self._lock_guard:
            lock = self._locks[(inst.id, timeframe)]
        with lock:
            return self._ingest(inst, timeframe, start, end, last)

    def _ingest(
        self, inst: Instrument, tf: str, start: datetime | None, end: datetime | None, last: datetime | None
    ) -> IngestionRun:
        started = self.now()
        session, provider = SESSIONS[inst.session], self.providers[inst.provider]
        end = min(end or started, started)
        catching_up, resume = False, None
        if start is None:
            # continue from the last stored bar, re-reading it in case the source corrected it
            start = last or end - (provider.first_lookback or DEFAULT_LOOKBACK[tf])
            catching_up = True
        start = floor_ts(session, tf, start)
        if start >= end:
            raise AppError(422, "invalid_range", "start must be before end")
        wanted: list[datetime] = []
        for ts in expected_bars(session, tf, start, end):
            if len(wanted) == provider.max_bars:
                if not catching_up:
                    raise AppError(422, "range_too_large", f"ask for at most {provider.max_bars} bars at a time")
                # take the oldest part now; the next run continues from there, leaving no hole
                end, resume = ts, ts.isoformat()
                break
            if bar_end(session, tf, ts) <= started:
                wanted.append(ts)

        run = IngestionRun(
            instrument_id=inst.id,
            timeframe=tf,
            provider=provider.name,
            started_at=started,
            status="ok",
            details={},
            **dict.fromkeys(("received", "inserted", "duplicates", "revised", "rejected", "missing"), 0),
        )
        breaker = self._breakers[provider.name]
        try:
            raw = self._call(provider, lambda: provider.fetch_candles(inst, tf, start, end))
        except ProviderError as e:
            breaker.failures += 1
            if breaker.failures >= BREAKER_FAILURES:
                breaker.open_until = self.now() + BREAKER_PAUSE
            run.status, run.error = "failed", str(e)[:300]
            log.warning("ingestion failed", extra={"symbol": inst.symbol, "timeframe": tf, "reason": run.error})
        else:
            breaker.failures, breaker.open_until = 0, None
            self._store(inst, tf, raw, wanted, (start, end), run)
            if resume:
                run.details = {**run.details, "continue_from": resume}
        run.finished_at = self.now()
        with self.database.transaction() as db:
            db.add(run)
        return run

    @staticmethod
    def _call[T](provider: Provider, fetch: Callable[[], T]) -> T:
        """Outside data can be malformed in ways nobody foresaw; that is a source failure,
        not a crash in MAX."""
        try:
            return fetch()
        except ProviderError:
            raise
        except Exception as e:
            log.exception("unexpected response", extra={"provider": provider.name})
            raise ProviderError(f"{provider.label}: unexpected response format") from e

    def _store(
        self,
        inst: Instrument,
        tf: str,
        raw: list[Bar],
        wanted: list[datetime],
        window: tuple[datetime, datetime],
        run: IngestionRun,
    ) -> None:
        session, provider, now = SESSIONS[inst.session], self.providers[inst.provider], self.now()
        rejected: list[dict[str, str]] = []
        good: dict[datetime, Bar] = {}
        run.received = len(raw)
        for bar in sorted(raw, key=lambda b: b.ts):
            ts = floor_ts(session, tf, bar.ts)
            reason = invalid_reason(bar)
            if reason is None and bar.ts > now:
                reason = "timestamp is in the future"
            elif reason is None and tf in INTRADAY and ts != bar.ts:
                reason = "timestamp does not line up with the timeframe"
            if reason:
                rejected.append({"ts": bar.ts.isoformat(), "reason": reason})
            elif bar_end(session, tf, ts) > now or not window[0] <= ts < window[1]:
                run.received -= 1  # still forming, or outside the request: not an error, not stored
            elif ts in good:
                run.duplicates += 1
            else:
                good[ts] = Bar(ts, bar.open, bar.high, bar.low, bar.close, bar.volume)

        data_class = "simulated" if provider.simulated else None
        with self.database.transaction() as db:
            mine = (
                Candle.instrument_id == inst.id,
                Candle.timeframe == tf,
                Candle.source == provider.name,
            )
            stored = {
                c.ts: c for c in db.scalars(select(Candle).where(*mine, Candle.ts >= window[0], Candle.ts < window[1]))
            }
            previous = db.scalar(
                select(Candle.close).where(*mine, Candle.ts < window[0]).order_by(Candle.ts.desc()).limit(1)
            )
            new, revisions, spikes = [], [], []
            for ts, bar in good.items():
                spike = tf not in ("1w", "1M") and is_spike(inst.asset_class, previous, bar.close)
                if spike:
                    spikes.append(ts.isoformat())
                previous = bar.close
                values = {f: getattr(bar, f) for f in PRICE_FIELDS}
                old = stored.get(ts)
                if old is None:
                    age = now - bar_end(session, tf, ts)
                    new.append(
                        {
                            **values,
                            "instrument_id": inst.id,
                            "timeframe": tf,
                            "ts": ts,
                            "source": provider.name,
                            "data_class": data_class or ("delayed" if age < RECENT else "historical"),
                            "flag": "spike" if spike else None,
                            "ingested_at": now,
                        }
                    )
                elif all(getattr(old, f) == v for f, v in values.items()):
                    run.duplicates += 1
                else:  # the source corrected a bar: take the correction, keep a record of it
                    revisions.append({"ts": ts.isoformat(), "old_close": str(old.close), "new_close": str(bar.close)})
                    db.execute(
                        update(Candle)
                        .where(Candle.id == old.id)
                        .values(**values, flag="spike" if spike else None, ingested_at=now)
                    )
            if new:
                db.execute(insert(Candle), new)
            run.inserted, run.revised, run.rejected = len(new), len(revisions), len(rejected)

        have = stored.keys() | good.keys()
        gaps = [ts for ts in wanted if ts not in have]
        run.missing = len(gaps)
        run.status = "warning" if rejected or gaps or spikes else "ok"
        details: dict[str, object] = {
            "rejected": rejected[:20],
            "revised": revisions[:20],
            "spikes": spikes[:20],
            "missing": [g.isoformat() for g in gaps[:20]],
        }
        if gaps and session.kind == "exchange":
            details["missing_note"] = "may be public holidays or days without a trade"
        run.details = {k: v for k, v in details.items() if v}

    # ---- reads -------------------------------------------------------------------------
    @staticmethod
    def _last_ts(db: Session, inst: Instrument, tf: str) -> datetime | None:
        return db.scalar(
            select(Candle.ts)
            .where(Candle.instrument_id == inst.id, Candle.timeframe == tf, Candle.source == inst.provider)
            .order_by(Candle.ts.desc())
            .limit(1)
        )

    @staticmethod
    def _last_run(db: Session, inst: Instrument, tf: str) -> IngestionRun | None:
        return db.scalar(
            select(IngestionRun)
            .where(IngestionRun.instrument_id == inst.id, IngestionRun.timeframe == tf)
            .order_by(IngestionRun.id.desc())
            .limit(1)
        )

    def freshness(self, db: Session, inst: Instrument, timeframe: str) -> Freshness:
        tf = self.fetch_timeframe(inst, timeframe)
        last = self._last_ts(db, inst, tf)
        if last is None:
            return Freshness("no_data", None, 0, f"no {timeframe} prices stored for {inst.symbol} yet")
        session, now = SESSIONS[inst.session], self.now()
        # One late bar is normal. Exchanges get two more days' grace for holidays.
        allowed = 3 if tf == "1d" and session.kind == "exchange" else 1
        missed = 0
        for ts in expected_bars(session, tf, last + timedelta(microseconds=1), now):
            if bar_end(session, tf, ts) <= now:
                missed += 1
            if missed > allowed:
                return Freshness("stale", last, missed, f"prices are out of date: last bar {last:%Y-%m-%d %H:%M} UTC")
        return Freshness("fresh", last, missed, None)

    def refresh(self, symbol: str, timeframe: str) -> str | None:
        """Fetch newer bars if any are due. Returns a warning instead of raising when the
        source fails, so stored prices can still be shown."""
        with self.database.transaction() as db:
            inst = self.instrument(db, symbol)
            tf = self.fetch_timeframe(inst, timeframe)
            last = self._last_ts(db, inst, tf)
            previous = self._last_run(db, inst, tf)
        session, now = SESSIONS[inst.session], self.now()
        if last is not None and not any(
            bar_end(session, tf, ts) <= now for ts in expected_bars(session, tf, last + timedelta(microseconds=1), now)
        ):
            return None  # already up to date
        if previous:
            wait = RETRY_INTRADAY if tf in INTRADAY or previous.status == "failed" else RETRY_DAILY
            if now - previous.finished_at < wait and "continue_from" not in previous.details:
                return previous.error
        if reason := self.source_problem(inst.provider):
            return f"{self.providers[inst.provider].label}: {reason}"
        run = self.ingest(symbol, tf)
        return run.error

    def candles(
        self,
        db: Session,
        inst: Instrument,
        timeframe: str,
        limit: int = 500,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Candle]:
        """Newest `limit` stored bars in the range, oldest first."""
        tf = self.fetch_timeframe(inst, timeframe)
        q = select(Candle).where(
            Candle.instrument_id == inst.id, Candle.timeframe == tf, Candle.source == inst.provider
        )
        if start:
            q = q.where(Candle.ts >= floor_ts(SESSIONS[inst.session], timeframe, start))
        if end:
            q = q.where(Candle.ts < end)
        derived = tf != timeframe
        take = limit * (32 if timeframe == "1M" else 8) if derived else limit
        rows = list(db.scalars(q.order_by(Candle.ts.desc()).limit(take)))[::-1]
        if not derived:
            return rows
        return self._aggregate(inst, timeframe, rows, end)[-limit:]

    def _aggregate(self, inst: Instrument, timeframe: str, daily: list[Candle], end: datetime | None) -> list[Candle]:
        """Weekly or monthly bars from daily ones. Periods that are cut off are left out."""
        session, now = SESSIONS[inst.session], self.now()
        cutoff = min(end, now) if end else now
        groups: dict[datetime, list[Candle]] = defaultdict(list)
        for c in daily:
            groups[floor_ts(session, timeframe, c.ts)].append(c)
        out = []
        for ts, days in groups.items():
            period_end = bar_end(session, timeframe, ts)
            if period_end > cutoff:
                continue  # not finished, or cut off by the requested range
            if days[0] is daily[0] and days[0].ts > next(expected_bars(session, "1d", ts, period_end)):
                continue  # our history starts part-way through this period
            volumes = [d.volume for d in days if d.volume is not None]
            out.append(
                Candle(  # transient: never added to a session
                    instrument_id=inst.id,
                    timeframe=timeframe,
                    ts=ts,
                    open=days[0].open,
                    high=max(d.high for d in days),
                    low=min(d.low for d in days),
                    close=days[-1].close,
                    volume=sum(volumes, Decimal(0)) if volumes else None,
                    source=inst.provider,
                    data_class=days[-1].data_class,
                    flag=None,
                    ingested_at=days[-1].ingested_at,
                )
            )
        return out

    def quote(self, symbol: str) -> tuple[Quote | None, str | None]:
        """(latest bid/ask or None, warning or None). Cached for a few seconds."""
        with self.database.transaction() as db:
            inst = self.instrument(db, symbol)
            cached = db.get(Quote, inst.id)
        provider, now = self.providers[inst.provider], self.now()
        if not provider.has_quotes:
            return None, None
        if cached and now - cached.received_at < QUOTE_TTL:
            return cached, None
        if reason := self.source_problem(provider.name):
            return None, f"{provider.label}: {reason}"
        try:
            q = self._call(provider, lambda: provider.fetch_quote(inst))
            if not (q.bid.is_finite() and q.ask.is_finite() and 0 < q.bid <= q.ask):
                raise ProviderError(f"{provider.label}: bid/ask prices make no sense")
        except ProviderError as e:
            return None, str(e)
        row = Quote(
            instrument_id=inst.id, bid=q.bid, ask=q.ask, source=provider.name, data_class="delayed", received_at=now
        )
        with self._lock_guard, self.database.transaction() as db:
            row = db.merge(row)
        return row, None
