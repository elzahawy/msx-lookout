"""Candlestick patterns on the most recent bars.

A pattern describes the shape of one to three bars. It is weak evidence on its own, which is
why reversal patterns are only reported after a move in the opposite direction.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class Ohlc:
    open: float
    high: float
    low: float
    close: float

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def range(self) -> float:
        return self.high - self.low

    @property
    def upper(self) -> float:
        return self.high - max(self.open, self.close)

    @property
    def lower(self) -> float:
        return min(self.open, self.close) - self.low

    @property
    def up(self) -> bool:
        return self.close > self.open

    @property
    def down(self) -> bool:
        return self.close < self.open


def find_patterns(bars: Sequence[Ohlc], lookback: int = 5) -> list[dict[str, str]]:
    """Patterns completed on the last bar. Needs `lookback` + 3 bars to judge the prior move."""
    if len(bars) < lookback + 3 or bars[-1].range <= 0:
        return []
    a, b, c = bars[-3:]
    found: list[dict[str, str]] = []

    def add(name: str, leaning: str) -> None:
        found.append({"name": name, "leaning": leaning})

    def moved(before: int) -> float:
        """Close-to-close move over `lookback` bars, ending just before the pattern starts."""
        end = len(bars) - before - 1
        return bars[end].close - bars[end - lookback].close

    if c.body <= 0.1 * c.range:
        add("doji", "neutral")
    elif c.body <= 0.35 * c.range:
        if c.lower >= 2 * c.body and c.upper <= 0.15 * c.range and moved(1) < 0:
            add("hammer", "bullish")
        if c.upper >= 2 * c.body and c.lower <= 0.15 * c.range and moved(1) > 0:
            add("shooting star", "bearish")

    if b.body > 0 and c.body > b.body:
        if b.down and c.up and c.open <= b.close and c.close >= b.open and moved(2) < 0:
            add("bullish engulfing", "bullish")
        if b.up and c.down and c.open >= b.close and c.close <= b.open and moved(2) > 0:
            add("bearish engulfing", "bearish")

    big = a.range > 0 and a.body >= 0.5 * a.range
    small = b.body <= 0.4 * a.body
    middle = (a.open + a.close) / 2
    if big and small:
        if a.down and c.up and c.close > middle and max(b.open, b.close) <= middle and moved(3) < 0:
            add("morning star", "bullish")
        if a.up and c.down and c.close < middle and min(b.open, b.close) >= middle and moved(3) > 0:
            add("evening star", "bearish")
    return found
