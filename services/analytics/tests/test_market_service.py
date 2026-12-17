"""Ingestion, storage, staleness and the market API, on a real SQLite file with a scripted source."""

from __future__ import annotations

import base64
import hashlib
import re
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import func, select

from max_analytics.errors import AppError
from max_analytics.market.announcements import classify, ingest_announcements, parse_feed
from max_analytics.market.catalog import sync_catalog
from max_analytics.market.providers import BidAsk, ProviderError, build_providers
from max_analytics.market.providers.base import HttpSource, Provider
from max_analytics.market.scheduler import MarketScheduler
from max_analytics.market.sessions import TIMEFRAMES
from max_analytics.market.validation import Bar
from max_analytics.models import AuditLog, AuthSession, Candle, CorporateAction, IngestionRun, Instrument

from .conftest import Harness, make_settings

BTC, EUR = "CRYPTO:BTCUSDT", "FX:EURUSD"
A = "alice@example.com"


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


NOW = utc(2026, 12, 16, 12)  # a Wednesday


def bar(ts: datetime, close: object = 100, **kw: object) -> Bar:
    c = D(str(close))
    return Bar(**{"ts": ts, "open": c, "high": c + 1, "low": c - 1, "close": c, "volume": D(5), **kw})


def rate(ts: datetime) -> Bar:
    return bar(ts, "1.1", high=D(2), low=D(1))


def days(n: int) -> list[Bar]:
    return [bar(utc(2026, 12, 16) - timedelta(days=i)) for i in range(n, 0, -1)]


class Scripted(Provider):
    label = "Scripted source"
    terms = "test"
    has_quotes = True

    def __init__(self, name: str = "binance", timeframes: tuple[str, ...] = TIMEFRAMES) -> None:
        self.name, self.timeframes = name, timeframes
        self.bars: list[Bar] = []
        self.error: Exception | None = None
        self.bid_ask = BidAsk(D(99), D(101))
        self.calls: list[tuple] = []

    def fetch_candles(self, inst, timeframe, start, end):
        self.calls.append((inst.symbol, timeframe, start, end))
        if self.error:
            raise self.error
        return [b for b in self.bars if start <= b.ts < end]

    def fetch_quote(self, inst):
        if self.error:
            raise self.error
        return self.bid_ask


class Clock:
    now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def env(tmp_path):
    src, ecb = Scripted(), Scripted("ecb", ("1d",))
    ecb.has_quotes = False
    h = Harness(tmp_path, providers={**build_providers(make_settings()), "binance": src, "ecb": ecb})
    h.m, h.src, h.ecb, h.clock = h.app.state.market, src, ecb, Clock()
    h.m.now = h.clock
    return h


def stored(env, symbol=BTC, tf="1d", **kw) -> list[Candle]:
    with env.app.state.database.transaction() as db:
        return env.m.candles(db, env.m.instrument(db, symbol), tf, **kw)


def fresh(env, symbol=BTC, tf="1d"):
    with env.app.state.database.transaction() as db:
        return env.m.freshness(db, env.m.instrument(db, symbol), tf)


# ---- ingestion ---------------------------------------------------------------------------
def test_history_is_stored_with_source_and_class(env):
    env.src.bars = days(5)
    run = env.m.ingest(BTC, "1d", start=utc(2026, 12, 11))
    assert (run.status, run.received, run.inserted, run.missing) == ("ok", 5, 5, 0)
    rows = stored(env)
    assert [c.ts.day for c in rows] == [11, 12, 13, 14, 15]
    assert {c.source for c in rows} == {"binance"} and all(c.ingested_at == NOW for c in rows)
    # the 15th closed 12 hours ago, the rest more than a day ago; nothing is called live
    assert [c.data_class for c in rows] == ["historical"] * 4 + ["delayed"]


def test_repeating_an_ingestion_adds_nothing(env):
    env.src.bars = days(5)
    env.m.ingest(BTC, "1d", start=utc(2026, 12, 11))
    run = env.m.ingest(BTC, "1d", start=utc(2026, 12, 11))
    assert (run.status, run.inserted, run.duplicates) == ("ok", 0, 5) and len(stored(env)) == 5


def test_duplicates_within_one_answer_are_counted(env):
    env.src.bars = [*days(2), *days(2)]
    run = env.m.ingest(BTC, "1d", start=utc(2026, 12, 14))
    assert (run.inserted, run.duplicates) == (2, 2)


def test_corrections_from_the_source_are_applied_and_recorded(env):
    env.src.bars = days(2)
    env.m.ingest(BTC, "1d", start=utc(2026, 12, 14))
    env.src.bars[0] = bar(utc(2026, 12, 14), 110)
    run = env.m.ingest(BTC, "1d", start=utc(2026, 12, 14))
    assert (run.revised, run.duplicates, run.inserted) == (1, 1, 0)
    assert run.details["revised"][0]["old_close"] == "100" and run.details["revised"][0]["new_close"] == "110"
    assert stored(env)[0].close == 110


def test_bad_bars_are_rejected_with_a_reason(env):
    good = days(3)
    env.src.bars = [good[0], bar(good[1].ts, high=D(1)), good[2]]
    run = env.m.ingest(BTC, "1d", start=utc(2026, 12, 13))
    assert (run.status, run.inserted, run.rejected, run.missing) == ("warning", 2, 1, 1)
    assert run.details["rejected"][0]["reason"]
    assert [c.ts.day for c in stored(env)] == [13, 15]


def test_misaligned_intraday_bars_are_rejected(env):
    env.src.bars = [bar(utc(2026, 12, 16, 10)), bar(utc(2026, 12, 16, 11, 7))]
    run = env.m.ingest(BTC, "1h", start=utc(2026, 12, 16, 10))
    assert (run.inserted, run.rejected) == (1, 1)


def test_the_bar_still_forming_is_not_stored(env):
    env.src.bars = [*days(1), bar(utc(2026, 12, 16))]
    run = env.m.ingest(BTC, "1d", start=utc(2026, 12, 15))
    assert (run.status, run.inserted, run.rejected) == ("ok", 1, 0)


def test_gaps_are_reported(env):
    env.src.bars = [b for b in days(5) if b.ts.day != 13]
    run = env.m.ingest(BTC, "1d", start=utc(2026, 12, 11))
    assert run.missing == 1 and run.details["missing"] == ["2026-12-13T00:00:00+00:00"]
    assert "missing_note" not in run.details  # crypto never closes: a gap is a gap


def test_exchange_gaps_may_be_holidays_and_weekends_are_not_gaps(env):
    env.ecb.bars = [rate(utc(2026, 12, d)) for d in (10, 11, 15)]
    run = env.m.ingest(EUR, "1d", start=utc(2026, 12, 10))
    assert run.details["missing"] == ["2026-12-14T00:00:00+00:00"] and "holiday" in run.details["missing_note"]


def test_sudden_moves_are_kept_but_flagged(env):
    env.src.bars = [bar(utc(2026, 12, 14), 100), bar(utc(2026, 12, 15), 30)]
    run = env.m.ingest(BTC, "1d", start=utc(2026, 12, 14))
    assert run.status == "warning" and [c.flag for c in stored(env)] == [None, "spike"]


def test_next_run_continues_from_the_last_bar(env):
    env.src.bars = days(5)
    env.m.ingest(BTC, "1d", start=utc(2026, 12, 11), end=utc(2026, 12, 14))
    run = env.m.ingest(BTC, "1d")
    assert env.src.calls[-1][2] == utc(2026, 12, 13)
    assert (run.inserted, run.duplicates, run.missing) == (2, 1, 0)


def test_long_catch_up_gets_past_a_long_suspension(env):
    """Prices on 1-2 December, nothing until the 12th, and only 4 days fetched per run."""
    env.src.max_bars = 4
    env.src.bars = [b for b in days(15) if b.ts.day <= 2 or b.ts.day >= 12]
    env.m.ingest(BTC, "1d", start=utc(2026, 12, 1), end=utc(2026, 12, 3))
    for _ in range(4):
        env.m.ingest(BTC, "1d")
    assert [c.ts.day for c in stored(env)] == [1, 2, 12, 13, 14, 15]


def test_range_checks(env):
    for args in ({"start": utc(2026, 12, 16), "end": utc(2026, 12, 1)}, {"start": utc(2027, 1, 1)}):
        with pytest.raises(AppError, match="start must be before end"):
            env.m.ingest(BTC, "1d", **args)
    with pytest.raises(AppError, match="at most 5000"):
        env.m.ingest(BTC, "1m", start=utc(2026, 1, 1))
    with pytest.raises(AppError, match="timeframe must be one of"):
        env.m.ingest(BTC, "2h")
    assert env.src.calls == []


# ---- failures ----------------------------------------------------------------------------
@pytest.mark.parametrize("error", [ProviderError("Scripted source: HTTP 503"), KeyError("surprise")])
def test_a_failed_fetch_is_recorded_and_keeps_old_prices(env, error):
    env.src.bars = days(2)
    env.m.ingest(BTC, "1d", start=utc(2026, 12, 14))
    env.src.error = error
    run = env.m.ingest(BTC, "1d")
    assert run.status == "failed" and "Scripted source" in run.error and "surprise" not in run.error
    with env.app.state.database.transaction() as db:
        assert db.scalar(select(func.count()).select_from(IngestionRun).where(IngestionRun.status == "failed")) == 1
    assert len(stored(env)) == 2


def test_source_is_paused_after_three_failures_then_tried_again(env):
    env.src.error = ProviderError("down")
    for _ in range(3):
        assert env.m.ingest(BTC, "1d").status == "failed"
    with pytest.raises(AppError, match="paused until 12:05"):
        env.m.ingest(BTC, "1d")
    assert len(env.src.calls) == 3
    env.clock.now += timedelta(minutes=6)
    env.src.error, env.src.bars = None, days(2)
    assert env.m.ingest(BTC, "1d").inserted == 2 and env.m.source_problem("binance") is None


# ---- staleness ---------------------------------------------------------------------------
def test_freshness_moves_from_no_data_to_fresh_to_stale(env):
    assert fresh(env).status == "no_data"
    env.src.bars = days(3)
    env.m.ingest(BTC, "1d", start=utc(2026, 12, 13))
    assert fresh(env).status == "fresh"
    env.clock.now += timedelta(days=3)
    f = fresh(env)
    assert f.status == "stale" and "out of date" in f.warning


def test_a_weekend_does_not_make_exchange_prices_stale(env):
    env.ecb.bars = [rate(utc(2026, 12, 11))]  # Friday
    env.clock.now = utc(2026, 12, 13, 12)  # Sunday
    env.m.ingest(EUR, "1d", start=utc(2026, 12, 11))
    assert fresh(env, EUR).missed_bars == 0
    env.clock.now = utc(2026, 12, 22, 12)
    assert fresh(env, EUR).status == "stale"


def test_refresh_only_calls_the_source_when_a_bar_is_due(env):
    env.src.bars = days(3)
    assert env.m.refresh(BTC, "1d") is None and len(env.src.calls) == 1
    env.m.refresh(BTC, "1d")
    assert len(env.src.calls) == 1  # nothing new can exist yet
    env.clock.now += timedelta(days=1)
    env.src.error = ProviderError("Scripted source: down")
    assert env.m.refresh(BTC, "1d") == "Scripted source: down"
    assert env.m.refresh(BTC, "1d") == "Scripted source: down" and len(env.src.calls) == 2  # still throttled


# ---- weekly and monthly from daily -------------------------------------------------------
def test_weekly_and_monthly_bars_are_built_from_complete_periods_only(env):
    start = utc(2026, 10, 14)  # a Wednesday, part-way through its week and month
    env.ecb.bars = [
        bar(d, 100 + i) for i in range(63) if (d := start + timedelta(days=i)).weekday() < 5
    ]  # fmt: skip
    env.m.ingest(EUR, "1d", start=start)
    weeks = stored(env, EUR, "1w")
    assert weeks[0].ts == utc(2026, 10, 19) and weeks[-1].ts == utc(2026, 12, 7)
    w = weeks[0]
    assert (w.open, w.high, w.low, w.close) == (D(105), D(110), D(104), D(109)) and w.volume == 25
    # November 2026 starts on a Sunday, so its first trading day is the 2nd
    assert [m.ts for m in stored(env, EUR, "1M")] == [utc(2026, 11, 1)]
    # a range that cuts through a week completes it at the start and leaves it out at the end
    cut = stored(env, EUR, "1w", start=utc(2026, 11, 4), end=utc(2026, 11, 18))
    assert [c.ts for c in cut] == [utc(2026, 11, 2), utc(2026, 11, 9)] and cut[0].volume == 25
    assert len(stored(env, EUR, "1w", limit=2)) == 2
    with pytest.raises(AppError, match="no 1h data"):
        stored(env, EUR, "1h")


# ---- catalogue, announcements, scheduler -------------------------------------------------
def test_catalogue_sync_respects_switched_off_instruments(env):
    db = env.app.state.database
    with db.transaction() as s:
        i = s.scalar(select(Instrument).where(Instrument.symbol == BTC))
        i.active, i.name = False, "old name"
    with db.transaction() as s:
        assert sync_catalog(s) == 0
    with db.transaction() as s:
        i = s.scalar(select(Instrument).where(Instrument.symbol == BTC))
        assert i.active is False and i.name == "Bitcoin / Tether"


FEED = """<rss version="2.0"><channel><title>x</title>
<item><title>Bank Muscat SAOG - Cash Dividend &amp; AGM</title><pubDate>12/17/2026 8:54:55 AM</pubDate>
<Link>https://www.msx.om/a.pdf</Link></item>
<item><title>Trading calendar</title><pubDate>12/16/2026 1:00:00 PM</pubDate><Link>https://www.msx.om/b.pdf</Link></item>
<item><title>Bad link</title><pubDate>12/16/2026 1:00:00 PM</pubDate><Link>javascript:alert(1)</Link></item>
<item><title>Bad date</title><pubDate>soon</pubDate><Link>https://www.msx.om/c.pdf</Link></item>
</channel></rss>"""


def feed(body: str) -> HttpSource:
    return HttpSource("MSX announcements", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)))


def test_announcements_are_parsed_matched_and_not_duplicated(env):
    db = env.app.state.database
    assert ingest_announcements(db, feed(FEED)) == 2 and ingest_announcements(db, feed(FEED)) == 0
    with db.transaction() as s:
        rows = s.execute(
            select(CorporateAction, Instrument.symbol)
            .outerjoin(Instrument, Instrument.id == CorporateAction.instrument_id)
            .order_by(CorporateAction.published_at.desc())
        ).all()
    (first, symbol), (second, none) = rows
    assert (symbol, first.kind, none, second.kind) == ("MSX:BKMB", "dividend", None, "other")
    assert first.title == "Bank Muscat SAOG - Cash Dividend & AGM"
    assert first.published_at == utc(2026, 12, 17, 4, 54, 55)  # Muscat is UTC+4
    with pytest.raises(ProviderError):
        parse_feed("<html>maintenance</html>")


@pytest.mark.parametrize(
    ("title", "kind"),
    [("Rights Issue result", "rights_issue"), ("Invitation to AGM", "meeting"), ("Office closed", "other")],
)
def test_announcement_kinds(title, kind):
    assert classify(title) == kind


def test_scheduler_updates_what_it_can_and_survives_errors(env, monkeypatch):
    seen = []

    def broken(_db):
        seen.append(1)
        raise RuntimeError("feed broke")

    monkeypatch.setattr("max_analytics.market.scheduler.ingest_announcements", broken)
    env.src.bars = days(3)
    env.ecb.error = RuntimeError("boom")
    sched = MarketScheduler(env.m, 3600)
    sched.run_once()
    assert {c[0] for c in env.src.calls} >= {BTC, "CRYPTO:ETHUSDT"} and len(stored(env)) == 3
    sched.run_once()
    assert seen == [1]  # announcements at most hourly
    sched.start()
    sched.stop()
    assert not any(t.name == "market-scheduler" for t in threading.enumerate())


# ---- API ---------------------------------------------------------------------------------
GETS = ["sources", "instruments", f"candles?symbol={BTC}", f"price?symbol={BTC}", "announcements", "ingestion-runs"]


def test_market_api_needs_sign_in_and_ingestion_needs_admin(env):
    for path in GETS:
        assert env.client.get(f"/api/v1/market/{path}").status_code == 401, path
    body = {"symbol": BTC, "timeframe": "1d"}
    assert env.client.post("/api/v1/market/ingest", json=body).status_code == 401
    ha = env.user(A)
    assert env.client.post("/api/v1/market/ingest", json=body, headers=ha).status_code == 403
    assert env.client.get("/api/v1/market/ingestion-runs", headers=ha).status_code == 403
    assert env.src.calls == []


def test_candles_endpoint_reports_source_status_and_warnings(env):
    ha = env.user(A)
    env.src.bars = days(3)
    r = env.client.get(f"/api/v1/market/candles?symbol={BTC.lower()}", headers=ha).json()
    assert (r["status"], r["source"], r["currency"], r["warnings"]) == ("fresh", "binance", "USDT", [])
    assert r["candles"][-1]["close"] == "100" and r["candles"][-1]["data_class"] == "delayed"
    env.clock.now += timedelta(days=4)
    env.src.error = ProviderError("Scripted source: HTTP 503")
    r = env.client.get(f"/api/v1/market/candles?symbol={BTC}", headers=ha).json()
    assert r["status"] == "stale" and len(r["warnings"]) == 2 and len(r["candles"]) == 3


def test_source_without_a_key_says_so_instead_of_showing_prices(env):
    r = env.client.get("/api/v1/market/price?symbol=NASDAQ:AAPL", headers=env.user(A)).json()
    assert r["price"] is None and r["status"] == "no_data" and any("API key" in w for w in r["warnings"])


def test_price_endpoint(env):
    ha = env.user(A)
    env.src.bars = [bar(utc(2026, 12, 16, 10), 100), bar(utc(2026, 12, 16, 11), 105)]
    r = env.client.get(f"/api/v1/market/price?symbol={BTC}", headers=ha).json()
    assert (r["price"], r["price_at"], r["bid"], r["ask"]) == ("105", "2026-12-16T12:00:00+00:00", "99", "101")
    env.clock.now += timedelta(minutes=1)
    env.src.bid_ask = BidAsk(D(101), D(99))  # crossed
    r = env.client.get(f"/api/v1/market/price?symbol={BTC}", headers=ha).json()
    assert r["bid"] is None and any("no sense" in w for w in r["warnings"])


def test_instrument_search_and_input_errors(env):
    ha = env.user(A)

    def get(path: str):
        return env.client.get(f"/api/v1/market/{path}", headers=ha)

    assert [i["symbol"] for i in get("instruments?q=bitcoin").json()] == [BTC]
    assert get("instruments?asset_class=forex").json()[0]["pip_size"] == "0.0001"
    assert get("candles?symbol=NOPE:X").status_code == 404
    assert get(f"candles?symbol={BTC}&timeframe=7m").status_code == 422
    assert get(f"candles?symbol={BTC}&start=0001-01-01T00:00:00").status_code == 422
    assert get(f"candles?symbol={BTC}&limit=0").status_code == 422
    assert len(get("sources").json()) == 5 and get("announcements").json() == []


def test_admin_ingest_is_audited_and_does_not_deadlock_the_session_update(env):
    """The sign-in row is due an update in the request's own session while ingestion writes
    through another connection. If the two overlapped, SQLite would time out as 'locked'."""
    ha = env.user(A)
    env.make_admin(A)
    db = env.app.state.database
    with db.transaction() as s:
        s.scalar(select(AuthSession)).last_seen_at = datetime.now(UTC) - timedelta(minutes=5)
    env.src.bars = days(3)
    started = datetime.now(UTC)
    body = {"symbol": BTC, "timeframe": "1d", "start": "2026-12-13T00:00:00"}
    r = env.client.post("/api/v1/market/ingest", json=body, headers=ha)
    assert r.status_code == 200 and r.json()["inserted"] == 3, r.text
    assert datetime.now(UTC) - started < timedelta(seconds=5)
    with db.transaction() as s:
        assert s.scalar(select(AuthSession)).last_seen_at >= started
        assert s.scalar(select(AuditLog).where(AuditLog.event == "market.ingest")).details["symbol"] == BTC
    runs = env.client.get("/api/v1/market/ingestion-runs?status=ok", headers=ha).json()
    assert runs[0]["symbol"] == BTC and runs[0]["inserted"] == 3


def test_simultaneous_requests_store_each_bar_once(env):
    env.src.bars = days(3)
    errors = []

    def go():
        try:
            env.m.ingest(BTC, "1d", start=utc(2026, 12, 13))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(stored(env)) == 3


def test_simulated_data_is_opt_in_and_always_labelled(harness_factory):
    h = harness_factory(enable_simulated_data=True)
    ha = h.user(A)
    r = h.client.get("/api/v1/market/candles?symbol=SIM:DEMO&timeframe=1h", headers=ha).json()
    assert r["candles"] and {c["data_class"] for c in r["candles"]} == {"simulated"} and "Made-up" in r["note"]
    off = harness_factory()
    assert off.client.get("/api/v1/market/candles?symbol=SIM:DEMO", headers=off.user(A)).status_code == 404


def test_api_docs_page_allows_only_its_own_script(h):
    r = h.client.get("/docs")
    script = next(s for s in r.headers["content-security-policy"].split("; ") if s.startswith("script-src"))
    inline = re.findall(r"<script>(.*?)</script>", r.text, re.S)
    assert len(inline) == 1 and "unsafe" not in script
    assert base64.b64encode(hashlib.sha256(inline[0].encode()).digest()).decode() in script
    assert "cdn.jsdelivr.net" not in h.client.get("/api/v1/health").headers["content-security-policy"]
