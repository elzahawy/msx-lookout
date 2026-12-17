"""Technical indicators: pure functions on lists of numbers, oldest first.

Each series has the same length as its input, with None until enough history exists.
Every value depends only on its own bar and earlier ones, so nothing looks ahead.
Floats are fine here: these are statistics about prices, not money.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import pairwise

Series = list[float | None]


def sma(x: Sequence[float], n: int) -> Series:
    return [None if i + 1 < n else math.fsum(x[i + 1 - n : i + 1]) / n for i in range(len(x))]


def ema(x: Sequence[float], n: int) -> Series:
    """Exponential average, started from the simple average of the first n values."""
    out: Series = [None] * len(x)
    if len(x) < n:
        return out
    k = 2 / (n + 1)
    value = math.fsum(x[:n]) / n
    out[n - 1] = value
    for i in range(n, len(x)):
        value += k * (x[i] - value)
        out[i] = value
    return out


def _wilder(x: Sequence[float], n: int) -> Series:
    """Wilder's smoothing: an exponential average with weight 1/n."""
    out: Series = [None] * len(x)
    if len(x) < n:
        return out
    value = math.fsum(x[:n]) / n
    out[n - 1] = value
    for i in range(n, len(x)):
        value += (x[i] - value) / n
        out[i] = value
    return out


def rsi(close: Sequence[float], n: int = 14) -> Series:
    """Wilder's RSI, 0-100. A completely flat stretch is 50 (neither side is stronger)."""
    moves = [b - a for a, b in pairwise(close)]
    up = _wilder([max(m, 0.0) for m in moves], n)
    down = _wilder([max(-m, 0.0) for m in moves], n)
    out: Series = [None]
    for u, d in zip(up, down, strict=True):
        if u is None or d is None:
            out.append(None)
        else:
            out.append(50.0 if u + d == 0 else 100 * u / (u + d))
    return out[: len(close)]


def macd(close: Sequence[float], fast: int = 12, slow: int = 26, signal: int = 9) -> tuple[Series, Series, Series]:
    """(MACD line, signal line, histogram)."""
    line: Series = [
        None if f is None or s is None else f - s for f, s in zip(ema(close, fast), ema(close, slow), strict=True)
    ]
    lead = sum(v is None for v in line)
    sig: Series = [None] * lead + ema([v for v in line if v is not None], signal)
    hist: Series = [None if a is None or b is None else a - b for a, b in zip(line, sig, strict=True)]
    return line, sig, hist


def bollinger(close: Sequence[float], n: int = 20, width: float = 2.0) -> tuple[Series, Series, Series]:
    """(lower, middle, upper): the average plus and minus `width` population standard deviations."""
    mid = sma(close, n)
    low: Series = []
    high: Series = []
    for i, m in enumerate(mid):
        if m is None:
            low.append(None)
            high.append(None)
            continue
        sd = math.sqrt(math.fsum((v - m) ** 2 for v in close[i + 1 - n : i + 1]) / n)
        low.append(m - width * sd)
        high.append(m + width * sd)
    return low, mid, high


def atr(high: Sequence[float], low: Sequence[float], close: Sequence[float], n: int = 14) -> Series:
    """Average true range with Wilder's smoothing. The first bar has no previous close, so it
    is not used."""
    tr = [max(high[i], close[i - 1]) - min(low[i], close[i - 1]) for i in range(1, len(close))]
    return ([None] + _wilder(tr, n))[: len(close)]


def volatility(close: Sequence[float], n: int = 20) -> float | None:
    """Sample standard deviation of the last n logarithmic returns (per bar, not annualised)."""
    if len(close) < n + 1 or n < 2:
        return None
    r = [math.log(b / a) for a, b in pairwise(close[-n - 1 :])]
    mean = math.fsum(r) / n
    return math.sqrt(math.fsum((v - mean) ** 2 for v in r) / (n - 1))


def swings(high: Sequence[float], low: Sequence[float], k: int = 3) -> tuple[list[int], list[int]]:
    """Indexes of swing highs and lows: the extreme of the k bars on each side. The last k bars
    can't be confirmed yet, so they never count. On a tie the earliest bar wins."""
    highs, lows = [], []
    for i in range(k, len(high) - k):
        if high[i] > max(high[i - k : i]) and high[i] >= max(high[i + 1 : i + k + 1]):
            highs.append(i)
        if low[i] < min(low[i - k : i]) and low[i] <= min(low[i + 1 : i + k + 1]):
            lows.append(i)
    return highs, lows


def cluster(levels: Sequence[float], tolerance: float) -> list[tuple[float, int]]:
    """Group nearby prices: (average price, how many touches), lowest first."""
    groups: list[list[float]] = []
    for v in sorted(levels):
        if groups and v - groups[-1][0] <= tolerance:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [(math.fsum(g) / len(g), len(g)) for g in groups]


FIB_RATIOS = (0.236, 0.382, 0.5, 0.618, 0.786)


def fibonacci(high: Sequence[float], low: Sequence[float]) -> dict | None:
    """Retracement levels of the largest move in the window, from its later end back."""
    if not high:
        return None
    top, bottom = max(high), min(low)
    if top <= bottom:
        return None
    # last occurrence, so the direction is that of the most recent leg
    i_top = len(high) - 1 - list(reversed(high)).index(top)
    i_bottom = len(low) - 1 - list(reversed(low)).index(bottom)
    if i_top == i_bottom:
        return None
    rising = i_top > i_bottom
    span = top - bottom
    levels = {r: top - r * span if rising else bottom + r * span for r in FIB_RATIOS}
    return {"direction": "up" if rising else "down", "high": top, "low": bottom, "levels": levels}
