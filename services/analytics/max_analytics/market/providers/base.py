"""The contract every market-data source implements, plus shared HTTP behaviour."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

import httpx

from ...models import Instrument
from ..validation import Bar


class ProviderError(Exception):
    """A source failed or answered with something unusable. The message is safe to show:
    it never contains URLs, keys or response bodies."""


@dataclass(frozen=True)
class BidAsk:
    bid: Decimal
    ask: Decimal


class Provider(ABC):
    name: str
    label: str
    timeframes: tuple[str, ...]
    terms: str  # where the data comes from and on what footing
    simulated = False
    has_quotes = False
    max_bars = 5000  # most bars fetched in one ingestion
    first_lookback: timedelta | None = None  # history to load the first time, if not the default

    @property
    def unavailable_reason(self) -> str | None:
        """Why this source can't be used right now (e.g. no API key), or None if usable."""
        return None

    @abstractmethod
    def fetch_candles(self, inst: Instrument, timeframe: str, start: datetime, end: datetime) -> list[Bar]:
        """Bars with start <= ts < end, oldest first. May include an unfinished last bar."""

    def fetch_quote(self, inst: Instrument) -> BidAsk:
        raise ProviderError(f"{self.label} does not provide bid/ask prices")


def dec(value: object, what: str) -> Decimal:
    try:
        return Decimal(str(value))
    except InvalidOperation as e:
        raise ProviderError(f"unreadable {what} in the response") from e


class HttpSource:
    """HTTP with a timeout and retries for temporary faults (network, 429, 5xx)."""

    def __init__(
        self,
        label: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        attempts: int = 3,
    ) -> None:
        self._label = label
        self._sleep = sleep
        self._attempts = attempts
        self._client = httpx.Client(timeout=20, transport=transport, headers={"User-Agent": "MAX/0.1"})

    def request(self, method: str, url: str, **kwargs: object) -> httpx.Response:
        problem = "no response"
        for attempt in range(self._attempts):
            delay = 0.5 * 3**attempt
            try:
                res = self._client.request(method, url, **kwargs)  # type: ignore[arg-type]
            except httpx.TimeoutException:
                problem = "timed out"
            except httpx.HTTPError as e:
                problem = f"connection failed ({type(e).__name__})"
            else:
                if res.status_code < 400:
                    return res
                problem = f"HTTP {res.status_code}"
                if res.status_code != 429 and res.status_code < 500:
                    break  # our request is wrong or refused: retrying won't help
                retry_after = res.headers.get("retry-after", "")
                if retry_after.isdigit():
                    delay = min(int(retry_after), 30)
            if attempt < self._attempts - 1:
                self._sleep(delay)
        raise ProviderError(f"{self._label}: {problem}")

    def json(self, method: str, url: str, **kwargs: object) -> object:
        res = self.request(method, url, **kwargs)
        try:
            return res.json()
        except ValueError as e:
            raise ProviderError(f"{self._label}: response was not valid JSON") from e
