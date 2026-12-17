"""Each source against controlled responses. Shapes were copied from real answers where the
source could be called without a key (Binance, ECB, MSX announcements). Twelve Data and MSX
prices follow the documented/legacy format and have NOT been confirmed against the live service."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal as D

import httpx
import pytest
from pydantic import SecretStr

from max_analytics.market.catalog import build_catalog
from max_analytics.market.providers import ProviderError, build_providers
from max_analytics.market.providers.binance import BinanceProvider
from max_analytics.market.providers.ecb import EcbProvider
from max_analytics.market.providers.msx import MsxProvider
from max_analytics.market.providers.simulated import SimulatedProvider
from max_analytics.market.providers.twelvedata import TwelveDataProvider
from max_analytics.models import Instrument

from .conftest import make_settings

KEY = "fake-test-value-123"


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def inst(symbol: str) -> Instrument:
    item = next(i for i in build_catalog(True) if i["symbol"] == symbol)
    return Instrument(**{"provider_expect": {}, **item})


class Fake:
    """Answers from a list (or a function) and remembers the requests and waits."""

    def __init__(self, *answers: object) -> None:
        self.answers, self.requests, self.waits = list(answers), [], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if callable(a):
            a = a(request)
        if isinstance(a, Exception):
            raise a
        return a

    @property
    def http(self) -> dict:
        return {"transport": httpx.MockTransport(self), "sleep": self.waits.append}


def kline(ts: datetime, close: str = "101.5") -> list:
    return [int(ts.timestamp() * 1000), "100", "102", "99", close, "12.5", 0, "0", 0, "0", "0", "0"]


BTC_DAY = ("1d", utc(2026, 1, 1), utc(2026, 1, 2))


def test_binance_candles_keep_exact_decimals():
    f = Fake(httpx.Response(200, json=[kline(utc(2026, 1, 1), "101.12345678")]))
    (bar,) = BinanceProvider(**f.http).fetch_candles(inst("CRYPTO:BTCUSDT"), *BTC_DAY)
    assert (bar.ts, bar.close, bar.volume) == (utc(2026, 1, 1), D("101.12345678"), D("12.5"))
    assert f.requests[0].url.params["symbol"] == "BTCUSDT"


def test_binance_pages_through_long_ranges():
    minute = 60_000
    first = int(utc(2026, 1, 1).timestamp() * 1000)

    def page(request: httpx.Request) -> httpx.Response:
        a, b = int(request.url.params["startTime"]), int(request.url.params["endTime"])
        rows = [kline(datetime.fromtimestamp(t / 1000, UTC)) for t in range(first, b + 1, minute) if t >= a][:1000]
        return httpx.Response(200, json=rows)

    f = Fake(page)
    bars = BinanceProvider(**f.http).fetch_candles(inst("CRYPTO:BTCUSDT"), "1m", utc(2026, 1, 1), utc(2026, 1, 3))
    assert len(bars) == 2880 == len({b.ts for b in bars}) and len(f.requests) == 3


def test_binance_quote_checks_the_symbol():
    good = {"symbol": "BTCUSDT", "bidPrice": "100.1", "askPrice": "100.2"}
    q = BinanceProvider(**Fake(httpx.Response(200, json=good)).http).fetch_quote(inst("CRYPTO:BTCUSDT"))
    assert (q.bid, q.ask) == (D("100.1"), D("100.2"))
    wrong = Fake(httpx.Response(200, json={**good, "symbol": "ETHUSDT"}))
    with pytest.raises(ProviderError):
        BinanceProvider(**wrong.http).fetch_quote(inst("CRYPTO:BTCUSDT"))


def test_temporary_faults_are_retried_and_permanent_ones_are_not():
    p = inst("CRYPTO:BTCUSDT")
    ok = httpx.Response(200, json=[kline(utc(2026, 1, 1))])
    f = Fake(httpx.ConnectTimeout("x"), httpx.Response(429, headers={"retry-after": "7"}), ok)
    assert len(BinanceProvider(**f.http).fetch_candles(p, *BTC_DAY)) == 1
    assert f.waits == [0.5, 7]

    down = Fake(httpx.Response(503))
    with pytest.raises(ProviderError, match="HTTP 503"):
        BinanceProvider(**down.http).fetch_candles(p, *BTC_DAY)
    assert len(down.requests) == 3

    refused = Fake(httpx.Response(400))
    with pytest.raises(ProviderError, match="HTTP 400"):
        BinanceProvider(**refused.http).fetch_candles(p, *BTC_DAY)
    assert len(refused.requests) == 1


@pytest.mark.parametrize("body", [b"<html>sorry</html>", b'{"code":1}', b"[[1]]"])
def test_binance_unexpected_bodies_are_source_errors(body):
    f = Fake(httpx.Response(200, content=body))
    with pytest.raises(ProviderError):
        BinanceProvider(**f.http).fetch_candles(inst("CRYPTO:BTCUSDT"), *BTC_DAY)


ECB_CSV = """KEY,FREQ,CURRENCY,CURRENCY_DENOM,TIME_PERIOD,OBS_VALUE
a,D,USD,EUR,2026-01-05,1.1000
a,D,USD,EUR,2026-01-06,1.2000
a,D,JPY,EUR,2026-01-05,176.00
a,D,JPY,EUR,2026-01-06,NaN
"""
ECB_ARGS = ("1d", utc(2026, 1, 5), utc(2026, 1, 7))


def test_ecb_direct_and_cross_rates():
    f = Fake(httpx.Response(200, text=ECB_CSV))
    eurusd = EcbProvider(**f.http).fetch_candles(inst("FX:EURUSD"), *ECB_ARGS)
    assert [(b.ts, b.close) for b in eurusd] == [(utc(2026, 1, 5), D("1.1000")), (utc(2026, 1, 6), D("1.2000"))]
    assert f.requests[0].url.path.endswith("/D.USD.EUR.SP00.A")
    assert f.requests[0].url.params["endPeriod"] == "2026-01-06"

    (usdjpy,) = EcbProvider(**f.http).fetch_candles(inst("FX:USDJPY"), *ECB_ARGS)
    assert usdjpy.close == D("160.000000")  # 176 / 1.1; the 6th has no yen rate, so no bar
    assert usdjpy.open == usdjpy.high == usdjpy.low == usdjpy.close and usdjpy.volume is None


def test_ecb_empty_and_wrong_answers():
    args = (inst("FX:EURUSD"), *ECB_ARGS)
    assert EcbProvider(**Fake(httpx.Response(200, text="")).http).fetch_candles(*args) == []
    with pytest.raises(ProviderError):
        EcbProvider(**Fake(httpx.Response(200, text="<html>maintenance</html>")).http).fetch_candles(*args)


def td_body(**meta: object) -> dict:
    return {
        "meta": {"symbol": "AAPL", "mic_code": "XNGS", "currency": "USD", **meta},
        "values": [
            {"datetime": "2026-01-05", "open": "1", "high": "2", "low": "1", "close": "1.5", "volume": "10"},
            {"datetime": "2026-01-06", "open": "1", "high": "2", "low": "1", "close": "1.5"},
        ],
        "status": "ok",
    }


TD_ARGS = ("1d", utc(2026, 1, 5), utc(2026, 1, 7))


def test_twelvedata_maps_bars_and_keeps_the_key_out_of_the_url():
    f = Fake(httpx.Response(200, json=td_body()))
    bars = TwelveDataProvider(SecretStr(KEY), **f.http).fetch_candles(inst("NASDAQ:AAPL"), *TD_ARGS)
    assert [b.volume for b in bars] == [D(10), None]
    assert KEY not in str(f.requests[0].url) and f.requests[0].headers["authorization"] == f"apikey {KEY}"


@pytest.mark.parametrize("meta", [{"mic_code": "XLON"}, {"currency": "EUR"}, {"symbol": "APPL"}])
def test_twelvedata_refuses_a_different_instrument(meta):
    f = Fake(httpx.Response(200, json=td_body(**meta)))
    with pytest.raises(ProviderError, match="different instrument"):
        TwelveDataProvider(SecretStr(KEY), **f.http).fetch_candles(inst("NASDAQ:AAPL"), *TD_ARGS)


def test_twelvedata_errors_are_explained_without_leaking_the_key():
    body = {"status": "error", "code": 401, "message": f"apikey {KEY} is wrong"}
    p = TwelveDataProvider(SecretStr(KEY), **Fake(httpx.Response(200, json=body)).http)
    with pytest.raises(ProviderError) as e:
        p.fetch_candles(inst("NASDAQ:AAPL"), *TD_ARGS)
    assert "API key refused" in str(e.value) and KEY not in str(e.value)


def test_sources_that_need_opting_in_are_off_by_default():
    reasons = {n: p.unavailable_reason for n, p in build_providers(make_settings()).items()}
    assert reasons["binance"] is None and reasons["ecb"] is None
    assert reasons["twelvedata"] and reasons["msx"] and reasons["simulated"]


def msx_answer(request: httpx.Request) -> httpx.Response:
    _, market, day, _ = json.loads(request.content)["sHiddens"].split("|")
    rows = []
    if market == "2" and day == "2026-12-14":
        traded = {"ClosePrice": "0.250", "High": "0.252", "Low": "0.249", "Volume": "1000", "NoOfTrades": "5"}
        idle = {"ClosePrice": "0.9", "High": "", "Low": "", "Volume": "0", "NoOfTrades": "0"}
        rows = [{"Symbol": "BKMB", **traded}, {"Symbol": "OTEL", **idle}]
    data = {"Data": [{"SectorList": [{"MarketWatchList": rows}]}]}
    return httpx.Response(200, json={"d": json.dumps(data) + "|asc|0"})


def test_msx_finds_a_share_in_any_market_and_never_invents_an_open():
    f = Fake(msx_answer)
    p = MsxProvider(True, pause=0, **f.http)
    (bar,) = p.fetch_candles(inst("MSX:BKMB"), "1d", utc(2026, 12, 11), utc(2026, 12, 15))
    assert (bar.ts, bar.open, bar.close) == (utc(2026, 12, 14), None, D("0.250"))
    assert len(f.requests) == 6  # two trading days x three markets
    assert p.fetch_candles(inst("MSX:OTEL"), "1d", utc(2026, 12, 11), utc(2026, 12, 15)) == []  # no trades
    assert len(f.requests) == 6  # second share served from memory


def test_msx_makes_no_request_while_switched_off():
    f = Fake(msx_answer)
    with pytest.raises(ProviderError):
        MsxProvider(False, pause=0, **f.http).fetch_candles(inst("MSX:BKMB"), *TD_ARGS)
    assert f.requests == []


def test_simulated_prices_are_repeatable():
    p, i = SimulatedProvider(True), inst("SIM:DEMO")
    a = p.fetch_candles(i, "1h", utc(2026, 1, 1), utc(2026, 1, 3))
    assert len(a) == 48 and a[10:20] == p.fetch_candles(i, "1h", utc(2026, 1, 1, 10), utc(2026, 1, 1, 20))
