"""Crypto prices from Binance's public market-data API (documented, no key needed)."""

from __future__ import annotations

from datetime import UTC, datetime

from ...models import Instrument
from ..sessions import TIMEFRAMES
from ..validation import Bar
from .base import BidAsk, HttpSource, Provider, ProviderError, dec

BASE = "https://data-api.binance.vision/api/v3"
PAGE = 1000


class BinanceProvider(Provider):
    name = "binance"
    label = "Binance public market data"
    timeframes = TIMEFRAMES  # Binance uses the same names
    terms = "Documented public market-data API; no key. Polled, so treat prices as delayed."
    has_quotes = True

    def __init__(self, **http: object) -> None:
        self._http = HttpSource(self.label, **http)  # type: ignore[arg-type]

    def fetch_candles(self, inst: Instrument, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        bars: list[Bar] = []
        cursor, last = int(start.timestamp() * 1000), int(end.timestamp() * 1000) - 1
        while cursor <= last:
            rows = self._http.json(
                "GET",
                f"{BASE}/klines",
                params={
                    "symbol": inst.provider_symbol,
                    "interval": timeframe,
                    "startTime": cursor,
                    "endTime": last,
                    "limit": PAGE,
                },
            )
            if not isinstance(rows, list) or any(not isinstance(r, list) or len(r) < 6 for r in rows):
                raise ProviderError(f"{self.label}: unexpected response format")
            bars += [
                Bar(
                    datetime.fromtimestamp(r[0] / 1000, UTC),
                    dec(r[1], "open"),
                    dec(r[2], "high"),
                    dec(r[3], "low"),
                    dec(r[4], "close"),
                    dec(r[5], "volume"),
                )
                for r in rows
            ]
            if len(rows) < PAGE:
                break
            cursor = rows[-1][0] + 1
        return bars

    def fetch_quote(self, inst: Instrument) -> BidAsk:
        d = self._http.json("GET", f"{BASE}/ticker/bookTicker", params={"symbol": inst.provider_symbol})
        if not isinstance(d, dict) or d.get("symbol") != inst.provider_symbol:
            raise ProviderError(f"{self.label}: unexpected response format")
        return BidAsk(dec(d.get("bidPrice"), "bid"), dec(d.get("askPrice"), "ask"))
