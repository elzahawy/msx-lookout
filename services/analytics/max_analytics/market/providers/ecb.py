"""Daily forex reference rates from the European Central Bank's official data API.

The ECB publishes ONE rate per currency per working day, against the euro. So:
- open = high = low = close (there is no intraday range), and there is no volume;
- pairs without the euro are computed from two ECB rates of the same date;
- these are reference rates, not prices anyone can trade at.
"""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from ...models import Instrument
from ..validation import Bar
from .base import HttpSource, Provider, ProviderError, dec

URL = "https://data-api.ecb.europa.eu/service/data/EXR/D.{currencies}.EUR.SP00.A"


class EcbProvider(Provider):
    name = "ecb"
    label = "European Central Bank reference rates"
    timeframes = ("1d",)
    terms = "Official public statistics. One reference rate per working day; not a tradable price."

    def __init__(self, **http: object) -> None:
        self._http = HttpSource(self.label, **http)  # type: ignore[arg-type]

    def fetch_candles(self, inst: Instrument, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        base, quote = inst.provider_symbol.split("/")
        needed = [c for c in (base, quote) if c != "EUR"]
        res = self._http.request(
            "GET",
            URL.format(currencies="+".join(needed)),
            params={
                "startPeriod": start.date().isoformat(),
                "endPeriod": (end - timedelta(microseconds=1)).date().isoformat(),
                "format": "csvdata",
            },
        )
        if not res.text.strip():
            return []  # the ECB answers with an empty body when no rate falls in the range
        rates: dict[str, dict[str, Decimal]] = {}
        reader = csv.DictReader(io.StringIO(res.text))
        if not {"CURRENCY", "TIME_PERIOD", "OBS_VALUE"} <= set(reader.fieldnames or ()):
            raise ProviderError(f"{self.label}: unexpected response format")
        for row in reader:
            if row["OBS_VALUE"] not in ("", "NaN"):
                rates.setdefault(row["TIME_PERIOD"], {"EUR": Decimal(1)})[row["CURRENCY"]] = dec(
                    row["OBS_VALUE"], "rate"
                )
        bars = []
        for day, r in sorted(rates.items()):
            if base in r and quote in r and r[base] > 0:
                # r[X] is "X per 1 EUR", so base/quote = r[quote] / r[base]
                value = r[quote] if base == "EUR" else (r[quote] / r[base]).quantize(Decimal("0.000001"))
                bars.append(Bar(datetime.fromisoformat(day).replace(tzinfo=UTC), value, value, value, value))
        return bars
