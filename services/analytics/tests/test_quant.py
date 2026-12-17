"""Indicators against published worked examples and hand-computed values, then the summary."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from max_analytics.models import Candle, Instrument
from max_analytics.quant import indicators as ind
from max_analytics.quant.analysis import analyse
from max_analytics.quant.patterns import Ohlc, find_patterns

# The RSI and EMA examples published by StockCharts ChartSchool (prices rounded to cents).
RSI_PRICES = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61,
              46.28, 46.28, 46.00, 46.03, 46.41, 46.22, 45.64]  # fmt: skip
RSI_EXPECTED = [70.53, 66.32, 66.55, 69.41, 66.36, 57.97]
EMA_PRICES = [22.27, 22.19, 22.08, 22.17, 22.18, 22.13, 22.23, 22.43, 22.24, 22.29, 22.15, 22.39, 22.38, 22.61, 23.36]
EMA_EXPECTED = [22.22, 22.21, 22.24, 22.27, 22.33, 22.52]


def test_rsi_matches_the_published_example():
    out = ind.rsi(RSI_PRICES)
    assert out[:14] == [None] * 14
    assert out[14:] == pytest.approx(RSI_EXPECTED, abs=0.1)  # their inputs had more decimals


def test_ema_matches_the_published_example():
    out = ind.ema(EMA_PRICES, 10)
    assert out[:9] == [None] * 9 and out[9:] == pytest.approx(EMA_EXPECTED, abs=0.006)


def test_small_examples_computed_by_hand():
    assert ind.sma([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]
    low, mid, high = ind.bollinger([2, 4, 4, 4, 5, 5, 7, 9], 8)  # mean 5, population deviation 2
    assert (low[-1], mid[-1], high[-1]) == (1, 5, 9)
    # true ranges: max(12,10)-min(9,10)=3, then max(13,11)-min(12,11)=2, then a gap down: max(8,12)-min(7,12)=5
    assert ind.atr([11, 12, 13, 8], [9, 9, 12, 7], [10, 11, 12, 7.5], 2) == [None, None, 2.5, 3.75]
    assert ind.volatility([1, math.e, 1], 2) == pytest.approx(math.sqrt(2))
    line, signal, hist = ind.macd([float(i) for i in range(60)])
    assert line[24] is None and line[25] == pytest.approx(7)  # a straight line lags by half the window
    assert signal[32] is None and signal[33] == pytest.approx(7) and hist[-1] == pytest.approx(0)


def test_edge_cases():
    assert ind.rsi([5.0] * 30)[-1] == 50 and ind.rsi([float(i) for i in range(1, 31)])[-1] == 100
    for f in (ind.rsi, lambda x: ind.sma(x, 20), lambda x: ind.ema(x, 20), lambda x: ind.atr(x, x, x)):
        assert f([]) == [] and f([1.0, 2.0]) == [None, None]
    assert ind.volatility([1.0] * 5) is None
    assert ind.fibonacci([], []) is None and ind.fibonacci([5.0], [5.0]) is None


def test_no_indicator_looks_ahead():
    """The value at a bar must not change when later bars arrive."""
    rng = random.Random(7)  # noqa: S311 - test data
    x = [100.0]
    for _ in range(150):
        x.append(x[-1] * math.exp(rng.gauss(0, 0.02)))
    hi, lo = [v * 1.01 for v in x], [v * 0.99 for v in x]
    for cut in (40, 90, 130):
        for f in (
            lambda n: ind.sma(x[:n], 20),
            lambda n: ind.ema(x[:n], 20),
            lambda n: ind.rsi(x[:n]),
            lambda n: ind.macd(x[:n])[2],
            lambda n: ind.bollinger(x[:n])[0],
            lambda n: ind.atr(hi[:n], lo[:n], x[:n]),
        ):
            assert f(cut) == f(len(x))[:cut]


def test_swings_fibonacci_and_clusters():
    path = [1, 2, 3, 4, 9, 4, 3, 2, 1, 2, 3, 4, 5]
    assert ind.swings(path, path) == ([4], [8])  # the final 5 is not confirmed yet
    up = ind.fibonacci([10, 20], [9, 15])
    assert up["direction"] == "up" and up["levels"][0.5] == 14.5
    down = ind.fibonacci([20, 12], [15, 10])
    assert down["direction"] == "down" and down["levels"][0.236] == pytest.approx(12.36)
    assert ind.cluster([10, 10.4, 20], 0.5) == [(10.2, 2), (20, 1)]


DOWN = [Ohlc(20 - i, 20.2 - i, 18.8 - i, 19 - i) for i in range(8)]  # ends at close 12
UP = [Ohlc(i + 1, i + 2.2, i + 0.8, i + 2) for i in range(8)]  # ends at close 9


@pytest.mark.parametrize(
    ("bars", "name"),
    [
        ([*DOWN, Ohlc(12, 12.55, 10, 12.5)], "hammer"),
        ([*UP, Ohlc(9.5, 12, 8.95, 9)], "shooting star"),
        ([*DOWN, Ohlc(11.9, 13.6, 11.8, 13.5)], "bullish engulfing"),
        ([*UP, Ohlc(9.1, 9.2, 7.4, 7.5)], "bearish engulfing"),
        ([*DOWN, Ohlc(11.8, 12, 11.5, 11.7), Ohlc(11.9, 13, 11.8, 12.9)], "morning star"),
        ([*UP, Ohlc(9.2, 9.5, 9, 9.3), Ohlc(9.1, 9.2, 8, 8.1)], "evening star"),
        ([*UP, Ohlc(9, 10, 8, 9.05)], "doji"),
    ],
)
def test_candlestick_patterns(bars, name):
    assert name in [p["name"] for p in find_patterns(bars)]


def test_reversal_patterns_need_a_move_to_reverse():
    assert find_patterns([*UP, Ohlc(9, 9.55, 7, 9.5)]) == []  # a hammer's shape, but after a rise
    assert find_patterns([*DOWN, Ohlc(12, 12, 12, 12)]) == []  # no range at all


# ---- the summary -------------------------------------------------------------------------
INST = Instrument(
    symbol="CRYPTO:T", name="Test", asset_class="crypto", currency="USDT", session="24x7", tick_size=D("0.01"),
)  # fmt: skip


def series(closes, flag=None, with_open=True, flat=False, volume=10) -> list[Candle]:
    t = datetime(2025, 1, 1, tzinfo=UTC)
    out = []
    for i, c in enumerate(closes):
        c = D(str(round(c, 2)))
        pad = D(0) if flat else D("0.5")
        out.append(
            Candle(
                ts=t + timedelta(days=i), open=c if with_open else None, high=c + pad, low=c - pad, close=c,
                volume=D(volume) if volume else None, source="binance", data_class="historical", flag=flag,
            )
        )  # fmt: skip
    return out


def test_summary_of_a_steady_rise():
    r = analyse(series([100 + i for i in range(250)]), INST, "1d")
    assert r["ok"] and r["trend"]["direction"] == "up" and r["last_close"] == 349
    assert r["averages"]["sma_20"] == 339.5 and r["averages"]["sma_200"] == 249.5
    assert r["rsi_14"] == 100 and any("overbought" in p for p in r["points_down"])  # the case against is kept
    assert r["change_pct"]["5_bars"] == round((349 / 344 - 1) * 100, 2)
    assert r["last_bar_closed_at"] == "2025-09-08T00:00:00+00:00" and r["volume"]["ratio"] == 1
    assert r["support"] == [] and r["resistance"] == []  # no swings in a straight line
    json_numbers = [v for v in r["averages"].values()]
    assert all(v is not None for v in json_numbers)


def test_summary_levels_are_on_the_right_side():
    wave = [100 + 10 * math.sin(i / 5) for i in range(200)]
    r = analyse(series(wave), INST, "1d")
    assert all(s["price"] < r["last_close"] and s["distance_pct"] < 0 for s in r["support"]) and r["support"]
    assert all(s["price"] > r["last_close"] and s["distance_pct"] > 0 for s in r["resistance"]) and r["resistance"]
    assert r["resistance"][-1]["touches"] >= 3


def test_summary_says_what_is_missing():
    short = analyse(series([100.0] * 20), INST, "1d")
    assert short["ok"] is False and "at least 35" in short["reason"] and "rsi_14" not in short
    r = analyse(series([100 + i % 7 for i in range(60)], flag="spike", with_open=False, volume=None), INST, "1d")
    text = " ".join(r["limits"])
    for expected in ("200-bar", "opening prices", "volume", "60 bar(s)"):
        assert expected in text
    assert r["candlestick_patterns"] == [] and r["averages"]["sma_200"] is None and r["volume"] is None
    flat = analyse(series([100 + i % 7 for i in range(60)], flat=True), INST, "1d")
    assert any("not real" in x for x in flat["limits"])
    constant = analyse(series([100.0] * 60, flat=True), INST, "1d")  # nothing moves: must not divide by zero
    assert constant["ok"] and constant["trend"]["direction"] == "sideways or unclear" and constant["fibonacci"] is None
