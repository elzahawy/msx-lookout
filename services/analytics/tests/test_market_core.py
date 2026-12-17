"""Sessions, timeframes, validation and the instrument catalogue (no database, no network)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal as D

import pytest

from max_analytics.market.catalog import build_catalog
from max_analytics.market.providers import build_providers
from max_analytics.market.sessions import SESSIONS, bar_end, expected_bars, floor_ts
from max_analytics.market.validation import Bar, invalid_reason, is_spike

from .conftest import make_settings


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def test_us_opening_bell_follows_daylight_saving():
    us = SESSIONS["US"]
    winter = list(expected_bars(us, "30m", utc(2026, 1, 15), utc(2026, 1, 16)))
    summer = list(expected_bars(us, "30m", utc(2026, 7, 15), utc(2026, 7, 16)))
    assert winter[0] == utc(2026, 1, 15, 14, 30) and summer[0] == utc(2026, 7, 15, 13, 30)
    assert len(winter) == len(summer) == 13


def test_last_bar_of_the_day_ends_at_the_close():
    us = SESSIONS["US"]
    # 6.5 hours of trading: the seventh 1h bar is only half an hour long
    bars = list(expected_bars(us, "1h", utc(2026, 1, 15), utc(2026, 1, 16)))
    assert len(bars) == 7 and bar_end(us, "1h", bars[-1]) == utc(2026, 1, 15, 21)


def test_msx_week_runs_sunday_to_thursday():
    msx = SESSIONS["MSX"]
    days = [t.day for t in expected_bars(msx, "1d", utc(2026, 12, 11), utc(2026, 12, 19))]
    assert days == [13, 14, 15, 16, 17]  # the 11th and 18th are Fridays
    assert floor_ts(msx, "1w", utc(2026, 12, 16)) == utc(2026, 12, 13)
    assert floor_ts(SESSIONS["US"], "1w", utc(2026, 12, 16)) == utc(2026, 12, 14)


@pytest.mark.parametrize(
    ("at", "is_open"),
    [
        (utc(2026, 12, 18, 21, 59), True),  # Friday, one minute before 17:00 New York
        (utc(2026, 12, 18, 22, 0), False),
        (utc(2026, 12, 20, 21, 59), False),
        (utc(2026, 12, 20, 22, 0), True),  # Sunday 17:00 New York
    ],
)
def test_forex_style_week(at, is_open):
    assert SESSIONS["24x5"].is_open(at) is is_open
    assert SESSIONS["24x7"].is_open(at)


def test_month_bars_cross_the_year_end():
    s = SESSIONS["24x7"]
    assert list(expected_bars(s, "1M", utc(2025, 11, 1), utc(2026, 2, 1))) == [
        utc(2025, 11, 1),
        utc(2025, 12, 1),
        utc(2026, 1, 1),
    ]
    assert bar_end(s, "1M", utc(2025, 12, 1)) == utc(2026, 1, 1)


T = utc(2026, 1, 5)


@pytest.mark.parametrize(
    ("bar", "reason"),
    [
        (Bar(T, D(10), D(12), D(9), D(11), D(5)), None),
        (Bar(T, None, D(12), D(9), D(11)), None),  # a missing open is allowed, not invented
        (Bar(T, D(10), D(9), D(12), D(11)), "high is below low"),
        (Bar(T, D(10), D(12), D(9), D(13)), "open or close is outside the high-low range"),
        (Bar(T, D(10), D(12), D(0), D(11)), "price is zero or negative"),
        (Bar(T, D(10), D(12), D(-1), D(11)), "price is zero or negative"),
        (Bar(T, D("NaN"), D(12), D(9), D(11)), "price is not a finite number"),
        (Bar(T, D(10), D("Infinity"), D(9), D(11)), "price is not a finite number"),
        (Bar(T, D(10), D(12), D(9), D(11), D(-5)), "volume is negative or not a number"),
        (Bar(T, D(10), D(12), D(9), D(11), D("NaN")), "volume is negative or not a number"),
    ],
)
def test_bar_validation(bar, reason):
    assert invalid_reason(bar) == reason


def test_spike_limits_depend_on_the_asset():
    assert is_spike("forex", D(1), D("1.2")) and not is_spike("crypto", D(1), D("1.2"))
    assert not is_spike("forex", None, D(5))


def test_catalogue_is_consistent():
    items = build_catalog(include_simulated=True)
    symbols = [i["symbol"] for i in items]
    assert len(set(symbols)) == len(symbols) and all(s == s.upper() for s in symbols)
    providers = build_providers(make_settings())
    for i in items:
        assert i["session"] in SESSIONS and i["provider"] in providers, i["symbol"]
        assert i["tick_size"] > 0 and i["lot_step"] > 0
    assert not any(i["symbol"].startswith("SIM:") for i in build_catalog())
