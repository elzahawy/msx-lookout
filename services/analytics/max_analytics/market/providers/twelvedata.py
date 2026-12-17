"""Stocks, funds, indices, metals and oil from Twelve Data (needs the owner's API key).

Ticker symbols are ambiguous: "WTI" alone is a US company, not oil. Every response states
which instrument it describes, and anything that doesn't match `provider_expect` is refused.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import SecretStr

from ...models import Instrument
from ..validation import Bar
from .base import HttpSource, Provider, ProviderError, dec

URL = "https://api.twelvedata.com/time_series"
INTERVALS = {
    "1m": "1min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "1h": "1h",
    "4h": "4h",
    "1d": "1day",
    "1w": "1week",
    "1M": "1month",
}
MAX_ROWS = 5000


class TwelveDataProvider(Provider):
    name = "twelvedata"
    label = "Twelve Data"
    timeframes = tuple(INTERVALS)
    terms = "Commercial vendor; the owner's own API key and plan apply. Many exchanges are delayed."

    def __init__(self, api_key: SecretStr | None, **http: object) -> None:
        self._key = api_key
        self._http = HttpSource(self.label, **http)  # type: ignore[arg-type]

    @property
    def unavailable_reason(self) -> str | None:
        return None if self._key and self._key.get_secret_value() else "needs an API key (MAX_TWELVEDATA_API_KEY)"

    def fetch_candles(self, inst: Instrument, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        if self._key is None:
            raise ProviderError(f"{self.label}: no API key configured")
        params = {
            "symbol": inst.provider_symbol,
            "interval": INTERVALS[timeframe],
            "start_date": start.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
            "end_date": end.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
            "timezone": "UTC",
            "order": "ASC",
            "outputsize": MAX_ROWS,
        }
        if mic := inst.provider_expect.get("mic_code"):
            params["mic_code"] = mic
        body = self._http.json(
            "GET", URL, params=params, headers={"Authorization": f"apikey {self._key.get_secret_value()}"}
        )
        if not isinstance(body, dict):
            raise ProviderError(f"{self.label}: unexpected response format")
        if body.get("status") == "error":
            code = body.get("code")
            if code == 400 and "no data" in str(body.get("message", "")).lower():
                return []
            hint = {401: "API key refused", 403: "not included in your plan", 429: "request limit reached"}
            raise ProviderError(f"{self.label}: {hint.get(code, f'error {code}')}")
        meta = body.get("meta") or {}
        for field, want in {"symbol": inst.provider_symbol, **inst.provider_expect}.items():
            if meta.get(field) != want:
                raise ProviderError(f"{self.label}: returned a different instrument than {inst.symbol} ({field})")
        return [
            Bar(
                datetime.fromisoformat(v["datetime"]).replace(tzinfo=UTC),
                dec(v.get("open"), "open"),
                dec(v.get("high"), "high"),
                dec(v.get("low"), "low"),
                dec(v.get("close"), "close"),
                dec(v["volume"], "volume") if v.get("volume") not in (None, "") else None,
            )
            for v in body.get("values", [])
        ]
