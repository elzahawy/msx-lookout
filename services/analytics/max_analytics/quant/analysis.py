"""One structured analysis of one instrument, computed only from stored finished bars.

It describes what prices did. It is not a prediction, a probability or a trading signal.
Points for both directions are always listed, so a reader sees the case against as well.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import Decimal

from ..market.service import MarketDataService
from ..market.sessions import INTRADAY, SESSIONS, bar_end
from ..models import Candle, Instrument
from . import indicators as ind
from .patterns import Ohlc, find_patterns

ENGINE = "quant-1"  # raise when a rule or formula changes, so saved results stay comparable
BARS = 400
MIN_BARS = 35  # enough for MACD's signal line; longer averages appear when history allows
SWING_WINDOW = 120


def _year(timeframe: str, kind: str) -> float | None:
    """Bars per year, for annualising volatility. Unknown for intraday bars of markets that close."""
    if timeframe == "1d":
        return 365 if kind == "24x7" else 252
    if timeframe in ("1w", "1M"):
        return 52 if timeframe == "1w" else 12
    return 365 * 86400 / INTRADAY[timeframe].total_seconds() if kind == "24x7" else None


def analyse(candles: Sequence[Candle], inst: Instrument, timeframe: str) -> dict:
    n = len(candles)
    base: dict = {
        "engine": ENGINE,
        "symbol": inst.symbol,
        "name": inst.name,
        "currency": inst.currency,
        "timeframe": timeframe,
        "bars_used": n,
    }
    if n < MIN_BARS:
        return {**base, "ok": False, "reason": f"only {n} finished bars stored; at least {MIN_BARS} are needed"}

    close = [float(c.close) for c in candles]
    high = [float(c.high) for c in candles]
    low = [float(c.low) for c in candles]
    last = close[-1]
    # one more decimal than the price itself, so averages aren't blurred
    digits = max(0, -int(inst.tick_size.normalize().as_tuple().exponent)) + 1

    def p(v: float | None) -> float | None:
        return None if v is None else round(v, digits)

    def pct(a: float, b: float) -> float:
        """How far a is above b, in percent."""
        return round((a / b - 1) * 100, 2)

    session = SESSIONS[inst.session]
    flat = all(h == lo for h, lo in zip(high, low, strict=True))  # one value per day (ECB)
    averages = {f"sma_{k}": p(ind.sma(close, k)[-1]) for k in (20, 50, 200)}
    averages |= {f"ema_{k}": p(ind.ema(close, k)[-1]) for k in (12, 26)}
    rsi = ind.rsi(close)[-1]
    line, signal, hist = (s[-1] for s in ind.macd(close))
    prev_hist = ind.macd(close)[2][-2]
    b_low, b_mid, b_high = (s[-1] for s in ind.bollinger(close))
    atr = ind.atr(high, low, close)[-1] or 0.0
    vol = ind.volatility(close)
    per_year = _year(timeframe, session.kind)

    w_high, w_low = high[-SWING_WINDOW:], low[-SWING_WINDOW:]
    i_high, i_low = ind.swings(w_high, w_low)
    levels = ind.cluster([w_high[i] for i in i_high] + [w_low[i] for i in i_low], atr * 0.5)

    def level(v: float, touches: int) -> dict:
        return {"price": p(v), "touches": touches, "distance_pct": pct(v, last)}

    support = [level(v, t) for v, t in reversed(levels) if v < last][:3]
    resistance = [level(v, t) for v, t in levels if v > last][:3]
    trend, why = _trend(last, averages, [w_high[i] for i in i_high], [w_low[i] for i in i_low])
    patterns = _patterns(candles) if not flat else []
    volume = _volume(candles)
    fib = ind.fibonacci(w_high, w_low)

    result = {
        **base,
        "ok": True,
        "last_close": p(last),
        "last_bar_start": candles[-1].ts.isoformat(),
        "last_bar_closed_at": bar_end(session, timeframe, candles[-1].ts).isoformat(),
        "source": candles[-1].source,
        "data_class": candles[-1].data_class,
        "change_pct": {
            f"{k}_bars": pct(last, close[-1 - k]) for k in (1, 5, 20, 60) if n > k
        },
        "range": {
            "bars": min(n, SWING_WINDOW),
            "high": p(max(w_high)),
            "low": p(min(w_low)),
            "below_high_pct": pct(last, max(w_high)),
            "above_low_pct": pct(last, min(w_low)),
        },
        "trend": {"direction": trend, "reasons": why},
        "averages": averages,
        "rsi_14": None if rsi is None else round(rsi, 1),
        "macd_12_26_9": {"line": p(line), "signal": p(signal), "histogram": p(hist)},
        "bollinger_20_2": {"lower": p(b_low), "middle": p(b_mid), "upper": p(b_high)},
        "atr_14": {"value": p(atr), "pct_of_price": round(atr / last * 100, 2)},
        "volatility_20": {
            "per_bar_pct": None if vol is None else round(vol * 100, 2),
            "annualised_pct": None if vol is None or per_year is None else round(vol * math.sqrt(per_year) * 100, 1),
        },
        "support": support,
        "resistance": resistance,
        "fibonacci": fib
        and {
            "move": fib["direction"],
            "high": p(fib["high"]),
            "low": p(fib["low"]),
            "levels": {f"{r * 100:.1f}%": p(v) for r, v in fib["levels"].items()},
        },
        "candlestick_patterns": patterns,
        "volume": volume,
    }  # fmt: skip
    result |= _points(result, hist, prev_hist)
    result["limits"] = _limits(candles, averages, flat, volume)
    return result


def _trend(last: float, avg: dict, highs: list[float], lows: list[float]) -> tuple[str, list[str]]:
    """Three checks; a direction needs at least two in favour and none against."""
    score_up = score_down = 0
    why = []
    s20, s50 = avg["sma_20"], avg["sma_50"]
    checks = [
        (last, s50, "price is {} its 50-bar average", "above", "below"),
        (s20, s50, "the 20-bar average is {} the 50-bar average", "above", "below"),
    ]
    for a, b, text, over, under in checks:
        if a is None or b is None or a == b:
            continue
        score_up += a > b
        score_down += a < b
        why.append(text.format(over if a > b else under))
    if len(highs) >= 2 and len(lows) >= 2:
        if highs[-1] > highs[-2] and lows[-1] > lows[-2]:
            score_up += 1
            why.append("the last two swing highs and lows are both rising")
        elif highs[-1] < highs[-2] and lows[-1] < lows[-2]:
            score_down += 1
            why.append("the last two swing highs and lows are both falling")
        else:
            why.append("swing highs and lows don't agree on a direction")
    if score_up >= 2 and score_down == 0:
        return "up", why
    if score_down >= 2 and score_up == 0:
        return "down", why
    return "sideways or unclear", why


def _patterns(candles: Sequence[Candle]) -> list[dict[str, str]]:
    recent = candles[-8:]
    if any(c.open is None for c in recent):
        return []  # shapes need a real opening price
    return find_patterns([Ohlc(float(c.open), float(c.high), float(c.low), float(c.close)) for c in recent])  # type: ignore[arg-type]


def _volume(candles: Sequence[Candle]) -> dict | None:
    """The last bar against the average of the 20 before it."""
    recent = [c.volume for c in candles[-21:]]
    if len(recent) < 21 or any(v is None for v in recent):
        return None
    average = sum(recent[:-1], Decimal(0)) / 20  # type: ignore[arg-type]
    if not average:
        return None
    return {
        "last": float(round(recent[-1], 4)),  # type: ignore[arg-type]
        "average_20": float(round(average, 4)),
        "ratio": float(round(recent[-1] / average, 2)),  # type: ignore[operator]
    }


def _points(r: dict, hist: float | None, prev_hist: float | None) -> dict:
    """The case for each direction, each point tied to a computed value."""
    up: list[str] = []
    down: list[str] = []
    if r["trend"]["direction"] == "up":
        up.append("trend checks point up")
    elif r["trend"]["direction"] == "down":
        down.append("trend checks point down")
    if (s200 := r["averages"]["sma_200"]) is not None and s200 != r["last_close"]:
        above = r["last_close"] > s200
        (up if above else down).append(f"price is {'above' if above else 'below'} its 200-bar average ({s200})")
    if (rsi := r["rsi_14"]) is not None:
        if rsi >= 70:
            down.append(f"RSI {rsi} is in the overbought zone (70 or more); strong trends can stay there")
        elif rsi <= 30:
            up.append(f"RSI {rsi} is in the oversold zone (30 or less); strong falls can stay there")
    if hist is not None and prev_hist is not None and hist != prev_hist:
        rising = hist > prev_hist
        (up if rising else down).append(f"MACD momentum is {'rising' if rising else 'falling'}")
    bands = r["bollinger_20_2"]
    if bands["upper"] is not None and bands["upper"] > bands["lower"]:
        if r["last_close"] > bands["upper"]:
            down.append("price closed above the upper Bollinger band, which is stretched")
        elif r["last_close"] < bands["lower"]:
            up.append("price closed below the lower Bollinger band, which is stretched")
    for pattern in r["candlestick_patterns"]:
        if pattern["leaning"] != "neutral":
            (up if pattern["leaning"] == "bullish" else down).append(
                f"{pattern['name']} on the last bar (weak evidence)"
            )
    return {"points_up": up, "points_down": down}


def _limits(candles: Sequence[Candle], averages: dict, flat: bool, volume: dict | None) -> list[str]:
    out = []
    if averages["sma_200"] is None:
        out.append("fewer than 200 bars, so there is no 200-bar average")
    if flat:
        out.append("one value per day: highs and lows are not real, so ATR is understated and patterns are left out")
    elif any(c.open is None for c in candles[-8:]):
        out.append("no opening prices, so candlestick patterns are left out")
    if volume is None:
        out.append("no usable volume data")
    if spikes := sum(c.flag == "spike" for c in candles):
        out.append(f"{spikes} bar(s) with an unusually large move; they could be real or an error in the source")
    return out


def analyse_symbol(market: MarketDataService, symbol: str, timeframe: str) -> dict:
    """Fetch what is due, then analyse the stored bars. Staleness is part of the answer."""
    problem = market.refresh(symbol, timeframe)
    with market.database.transaction() as db:
        inst = market.instrument(db, symbol)
        candles = market.candles(db, inst, timeframe, BARS)
        fresh = market.freshness(db, inst, timeframe)
    result = analyse(candles, inst, timeframe)
    result["status"] = fresh.status
    result["warnings"] = [w for w in (fresh.warning, problem) if w]
    return result
