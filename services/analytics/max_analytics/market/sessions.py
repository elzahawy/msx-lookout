"""Timeframes and trading sessions.

Conventions
- A bar is identified by its start time in UTC.
- Daily bars are stamped 00:00 UTC of the trading date, weekly bars on the first day of the
  trading week (Sunday for MSX, Monday elsewhere), monthly bars on the 1st.
- Exchange holidays are not modelled: no free authoritative calendar covers every market.
  A missing exchange day is therefore reported as a *possible* holiday, never as certain.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

INTRADAY: dict[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "30m": timedelta(minutes=30),
    "1h": timedelta(hours=1),
    "4h": timedelta(hours=4),
}
TIMEFRAMES: tuple[str, ...] = (*INTRADAY, "1d", "1w", "1M")
_DAY = timedelta(days=1)
_NY = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Session:
    kind: Literal["24x7", "24x5", "exchange"]
    tz: str = "UTC"
    days: frozenset[int] = frozenset(range(7))  # Monday = 0
    open: time = time(0, 0)
    close: time = time(0, 0)
    week_start: int = 0

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.tz)

    def trades_on(self, d: date) -> bool:
        return d.weekday() in self.days

    def open_utc(self, d: date) -> datetime:
        return datetime.combine(d, self.open, self.zone).astimezone(UTC)

    def close_utc(self, d: date) -> datetime:
        if self.kind == "24x7":
            return _midnight(d) + _DAY
        if self.kind == "24x5":  # the FX day ends at 17:00 New York
            return datetime.combine(d, time(17), _NY).astimezone(UTC)
        return datetime.combine(d, self.close, self.zone).astimezone(UTC)

    def is_open(self, at: datetime) -> bool:
        if self.kind == "24x7":
            return True
        if self.kind == "24x5":  # Sunday 17:00 to Friday 17:00 New York
            ny = at.astimezone(_NY)
            wd, after_five = ny.weekday(), ny.time() >= time(17)
            return (wd in (0, 1, 2, 3)) or (wd == 4 and not after_five) or (wd == 6 and after_five)
        local = at.astimezone(self.zone)
        return self.trades_on(local.date()) and self.open <= local.time() < self.close


_WEEKDAYS = frozenset({0, 1, 2, 3, 4})
SESSIONS: dict[str, Session] = {
    "24x7": Session("24x7"),
    "24x5": Session("24x5", days=_WEEKDAYS),
    "US": Session("exchange", "America/New_York", _WEEKDAYS, time(9, 30), time(16)),
    "LSE": Session("exchange", "Europe/London", _WEEKDAYS, time(8), time(16, 30)),
    "XETRA": Session("exchange", "Europe/Berlin", _WEEKDAYS, time(9), time(17, 30)),
    "TSE": Session("exchange", "Asia/Tokyo", _WEEKDAYS, time(9), time(15, 30)),
    "HKEX": Session("exchange", "Asia/Hong_Kong", _WEEKDAYS, time(9, 30), time(16)),
    # ECB publishes one reference rate per working day at around 16:00 Central European time.
    "ECB": Session("exchange", "Europe/Berlin", _WEEKDAYS, time(14, 15), time(16, 30)),
    # Sunday to Thursday. The close is set late on purpose: it only decides when a day's
    # figures count as final, and MSX publishes them after trading ends.
    "MSX": Session("exchange", "Asia/Muscat", frozenset({6, 0, 1, 2, 3}), time(10), time(15), week_start=6),
}


def _midnight(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _next_month(ts: datetime) -> datetime:
    return (ts.replace(day=1) + timedelta(days=32)).replace(day=1)


def floor_ts(session: Session, timeframe: str, ts: datetime) -> datetime:
    """Start of the bar that contains `ts`."""
    ts = ts.astimezone(UTC)
    if timeframe in INTRADAY:
        step = INTRADAY[timeframe]
        if session.kind == "exchange":  # exchange bars count from the opening bell, not midnight
            anchor = session.open_utc(ts.astimezone(session.zone).date())
        else:
            anchor = _midnight(ts.date())
        return anchor + step * ((ts - anchor) // step)
    day = _midnight(ts.date())
    if timeframe == "1d":
        return day
    if timeframe == "1w":
        return day - _DAY * ((day.weekday() - session.week_start) % 7)
    if timeframe == "1M":
        return day.replace(day=1)
    raise ValueError(f"unknown timeframe {timeframe!r}")


def bar_end(session: Session, timeframe: str, ts: datetime) -> datetime:
    """When the bar starting at `ts` is final."""
    if timeframe in INTRADAY:
        end = ts + INTRADAY[timeframe]
        if session.kind == "exchange":
            return min(end, session.close_utc(ts.astimezone(session.zone).date()))
        return end
    if timeframe == "1d":
        return session.close_utc(ts.date())
    return ts + timedelta(days=7) if timeframe == "1w" else _next_month(ts)


def expected_bars(session: Session, timeframe: str, start: datetime, end: datetime) -> Iterator[datetime]:
    """Bar start times the session should produce in [start, end)."""
    if timeframe in INTRADAY:
        step = INTRADAY[timeframe]
        if session.kind == "exchange":
            d = start.astimezone(session.zone).date()
            while (open_at := session.open_utc(d)) < end:
                if session.trades_on(d):
                    ts, close = open_at, session.close_utc(d)
                    while ts < close and ts < end:
                        if ts >= start:
                            yield ts
                        ts += step
                d += _DAY
            return
        ts = floor_ts(session, timeframe, start)
        while ts < end:
            if ts >= start and session.is_open(ts):
                yield ts
            ts += step
        return
    ts = floor_ts(session, timeframe, start)
    while ts < end:
        if ts >= start and (timeframe != "1d" or session.trades_on(ts.date())):
            yield ts
        ts = _next_month(ts) if timeframe == "1M" else ts + (_DAY if timeframe == "1d" else _DAY * 7)
