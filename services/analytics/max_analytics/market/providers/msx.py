"""Muscat Stock Exchange daily prices from msx.om's own website endpoint.

OFF BY DEFAULT. The endpoint is undocumented and MSX has published no permission to use it,
so the owner must switch it on deliberately (MAX_MSX_UNOFFICIAL_API=true).
MSX's history has no opening price, so `open` is empty rather than guessed.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, date, datetime, timedelta

from ...models import Instrument
from ..sessions import SESSIONS
from ..validation import Bar
from .base import HttpSource, Provider, ProviderError, dec

URL = "https://www.msx.om/APIPage.aspx/GetPageDataHistory"
MARKETS = (1, 2, 3)  # regular, parallel, under monitoring; companies move between them


class MsxProvider(Provider):
    name = "msx"
    label = "Muscat Stock Exchange website"
    timeframes = ("1d",)
    max_bars = 60  # trading days; each one costs three requests
    first_lookback = timedelta(days=14)  # more history: ask for it explicitly (ingest command)
    terms = "UNOFFICIAL: undocumented website endpoint, permission not confirmed. Off unless the owner enables it."

    def __init__(self, enabled: bool, pause: float = 0.6, **http: object) -> None:
        self._enabled = enabled
        self._pause = pause
        self._http = HttpSource(self.label, **http)  # type: ignore[arg-type]
        # one response lists every share in a market, so keep recent days for the next share
        self._days: dict[date, tuple[float, dict[str, dict]]] = {}

    @property
    def unavailable_reason(self) -> str | None:
        return None if self._enabled else "switched off: unofficial source (MAX_MSX_UNOFFICIAL_API=true to enable)"

    def _day(self, d: date) -> dict[str, dict]:
        hit = self._days.get(d)
        if hit and time.monotonic() - hit[0] < 600:
            return hit[1]
        rows: dict[str, dict] = {}
        for market in MARKETS:
            rows |= self._market_day(market, d)
            if self._pause:
                time.sleep(self._pause)  # be gentle with the website
        if len(self._days) > 400:
            self._days.clear()
        self._days[d] = (time.monotonic(), rows)
        return rows

    def _market_day(self, market: int, d: date) -> dict[str, dict]:
        body = self._http.json("POST", URL, json={"sHiddens": f"8|{market}|{d}|{d}"})
        try:
            raw = body["d"]  # type: ignore[index]
            # double-encoded JSON followed by a "|asc|0" tail
            data = json.loads(raw[: raw.rindex("}") + 1])
            return {
                r["Symbol"]: r
                for mkt in data.get("Data") or []
                for sector in mkt.get("SectorList") or []
                for r in sector.get("MarketWatchList") or []
            }
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise ProviderError(f"{self.label}: unexpected response format") from e

    def fetch_candles(self, inst: Instrument, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        if not self._enabled:
            raise ProviderError(f"{self.label}: switched off")
        days = [
            d
            for i in range((end.date() - start.date()).days + 1)
            if SESSIONS["MSX"].trades_on(d := start.date() + timedelta(days=i))
            and datetime(d.year, d.month, d.day, tzinfo=UTC) < end
        ]
        bars = []
        for d in days:
            r = self._day(d).get(inst.provider_symbol)
            if r is None or not r.get("ClosePrice") or r.get("NoOfTrades") in ("0", 0):
                continue  # did not trade that day
            close = dec(r["ClosePrice"], "close")
            bars.append(
                Bar(
                    datetime(d.year, d.month, d.day, tzinfo=UTC),
                    None,
                    dec(r["High"], "high") if r.get("High") else close,
                    dec(r["Low"], "low") if r.get("Low") else close,
                    close,
                    dec(r["Volume"], "volume") if r.get("Volume") not in (None, "") else None,
                )
            )
        return bars
