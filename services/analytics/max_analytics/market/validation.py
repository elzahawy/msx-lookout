"""Bar validation. A bar that fails is rejected with a reason and never stored."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class Bar:
    ts: datetime
    open: Decimal | None
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None = None


# A close-to-close move beyond this share is kept but flagged: it may be a bad tick, a split
# or a real crash, and silently dropping a real crash would be worse than marking it.
SPIKE = {
    "equity": Decimal("0.25"),
    "etf": Decimal("0.25"),
    "index": Decimal("0.15"),
    "forex": Decimal("0.10"),
    "metal": Decimal("0.15"),
    "commodity": Decimal("0.30"),
    "crypto": Decimal("0.40"),
}


def invalid_reason(bar: Bar) -> str | None:
    prices = [p for p in (bar.open, bar.high, bar.low, bar.close) if p is not None]
    if any(not p.is_finite() for p in prices):
        return "price is not a finite number"
    if any(p <= 0 for p in prices):
        return "price is zero or negative"
    if bar.high < bar.low:
        return "high is below low"
    if max(prices) > bar.high or min(prices) < bar.low:
        return "open or close is outside the high-low range"
    if bar.volume is not None and (not bar.volume.is_finite() or bar.volume < 0):
        return "volume is negative or not a number"
    return None


def is_spike(asset_class: str, previous_close: Decimal | None, close: Decimal) -> bool:
    limit = SPIKE.get(asset_class)
    if limit is None or not previous_close:
        return False
    return abs(close / previous_close - 1) > limit
