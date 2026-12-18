"""Price alerts (when they fire, and when they must not) and alerts sent in by TradingView."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select, update

from max_analytics.market.catalog import build_catalog
from max_analytics.market.providers import BidAsk, ProviderError
from max_analytics.market.tradingview import chart_for
from max_analytics.models import AuthSession, Instrument, Notification, PriceAlert, User
from max_analytics.models.base import utcnow
from max_analytics.services import alerts as alerts_module

from .test_market_service import BTC, NOW, Clock, Scripted, bar, utc

ALERTS, NOTES, HOOK = "/api/v1/me/alerts", "/api/v1/me/notifications", "/api/v1/me/tradingview-webhook"


@pytest.fixture
def w(harness_factory):
    """App with a scripted price source at 100 (bid 99, ask 101) and one signed-in user."""
    source = Scripted()
    source.bars = [bar(utc(2026, 12, 16, i)) for i in range(12)]
    h = harness_factory(providers={"binance": source})
    h.clock = Clock()
    h.app.state.market.now = h.clock
    h.source, h.watcher = source, h.app.state.alert_watcher
    h.alice = h.user("alice@example.com")
    return h


def add(w, condition: str, level: str, who: dict | None = None, created: datetime = NOW) -> str:
    body = {"symbol": BTC, "condition": condition, "threshold": level}
    r = w.client.post(ALERTS, headers=who or w.alice, json=body)
    assert r.status_code == 201, r.text
    with w.app.state.database.transaction() as db:
        db.execute(update(PriceAlert).where(PriceAlert.id == r.json()["id"]).values(created_at=created))
    return r.json()["id"]


def notes(w, who: dict | None = None) -> dict:
    return w.client.get(NOTES, headers=who or w.alice).json()


def only_alert(w) -> dict:
    return w.client.get(ALERTS, headers=w.alice).json()[0]


def later(w, hours: int, *bars) -> int:
    """Move time on, with these new hourly bars, and check the alerts."""
    w.clock.now = NOW + timedelta(hours=hours)
    w.source.bars += bars
    return w.watcher.run_once()


# ---- firing --------------------------------------------------------------------------------
def test_fires_once_and_tells_the_user(w):
    add(w, "above", "98.5")
    assert w.watcher.run_once() == 1
    assert w.watcher.run_once() == 0
    n = notes(w)
    assert n["unread"] == 1 and len(n["items"]) == 1
    item = n["items"][0]
    assert item["title"] == "Bitcoin / Tether is above 98.5 USDT"
    assert item["price"] == "99" and "binance" in item["body"] and "UTC" in item["body"]
    a = only_alert(w)
    assert a["active"] is False and a["fired_price"] == "99" and a["fired_at"]
    assert w.client.post(f"{NOTES}/read", headers=w.alice).status_code == 200
    assert notes(w)["unread"] == 0


def test_prices_are_readable():
    shown = [alerts_module._tidy(D(p)) for p in ("46169.93000000", "100", "0.00001200", "50000")]
    assert shown == ["46,169.93", "100", "0.000012", "50,000"]


@pytest.mark.parametrize(
    ("condition", "level", "fires"),
    [("above", "99", 1), ("above", "99.01", 0), ("below", "101", 1), ("below", "100.99", 0)],
)
def test_exact_level_and_spread(w, condition, level, fires):
    """Equal counts as reached. "above" needs the bid and "below" the ask."""
    add(w, condition, level)
    assert w.watcher.run_once() == fires


def test_prices_from_before_the_alert_never_count(w):
    w.source.bars[5] = bar(utc(2026, 12, 16, 5), 100, high=D(500), low=D(1))
    add(w, "above", "400")
    add(w, "below", "5")
    assert w.watcher.run_once() == 0


def test_bar_already_running_counts_with_its_close_only(w):
    half_past = NOW + timedelta(minutes=30)
    add(w, "above", "150", created=half_past)
    assert later(w, 1, bar(NOW, 100, high=D(200))) == 0  # the high may be older than the alert
    assert later(w, 2, bar(NOW + timedelta(hours=1), 160, high=D(161))) == 1


def test_level_touched_between_checks_is_noticed_with_its_time(w):
    add(w, "above", "150")
    touched = bar(NOW + timedelta(hours=1), 100, high=D(155))
    assert later(w, 6, bar(NOW), touched, *(bar(NOW + timedelta(hours=i)) for i in range(2, 6))) == 1
    item = notes(w)["items"][0]
    assert item["price"] == "155" and item["event_at"].startswith("2026-12-16T14:00")


def test_source_down_is_shown_and_does_not_fire(w):
    add(w, "above", "98.5")
    w.source.error = ProviderError("source down")
    assert w.watcher.run_once() == 0
    a = only_alert(w)
    assert a["active"] and a["problem"] and a["checked_at"]
    w.source.error = None
    assert later(w, 1) == 1
    assert only_alert(w)["problem"] is None


def test_nonsense_quote_does_not_fire(w):
    add(w, "above", "98.5")
    w.source.bid_ask = BidAsk(D(5000), D(1))
    assert w.watcher.run_once() == 0


def test_one_broken_symbol_does_not_stop_the_others(w, monkeypatch):
    with w.app.state.database.transaction() as db:
        uid = db.scalar(select(User.id))
        db.add(PriceAlert(user_id=uid, symbol="GONE:X", condition="above", threshold=D(1), created_at=NOW))
        db.add(PriceAlert(user_id=uid, symbol="CRYPTO:ETHUSDT", condition="above", threshold=D(1), created_at=NOW))
    add(w, "above", "98.5")
    real = w.app.state.market.refresh

    def refresh(symbol, tf):
        if "ETH" in symbol:
            raise RuntimeError("boom")
        return real(symbol, tf)

    monkeypatch.setattr(w.app.state.market, "refresh", refresh)
    assert w.watcher.run_once() == 1
    left = {a["symbol"]: a["problem"] for a in w.client.get(ALERTS, headers=w.alice).json() if a["active"]}
    assert "no prices" in left["GONE:X"] and "try again" in left["CRYPTO:ETHUSDT"]


def test_deleted_while_checking_does_not_fire(w):
    alert_id = add(w, "above", "98.5")
    with w.app.state.database.transaction() as db:
        alert = db.get(PriceAlert, alert_id)
        inst = db.scalar(select(Instrument).where(Instrument.symbol == BTC))
    w.client.delete(f"{ALERTS}/{alert_id}", headers=w.alice)
    assert w.watcher._fire(alert, inst, D(99), NOW) is False
    assert notes(w)["items"] == []


def test_alerts_only_reach_their_owner(w):
    bob = w.user("bob@example.com")
    add(w, "above", "98.5")
    w.watcher.run_once()
    assert notes(w, bob) == {"unread": 0, "items": []}
    w.client.post(f"{NOTES}/read", headers=bob)
    assert notes(w)["unread"] == 1


def test_switched_off_accounts_get_nothing(w):
    add(w, "above", "98.5")
    with w.app.state.database.transaction() as db:
        db.execute(update(User).values(is_active=False))
    assert w.watcher.run_once() == 0


def test_alert_that_could_never_fire_is_refused(harness_factory):
    h = harness_factory()  # real sources: no Twelve Data key, MSX prices off
    who = h.user("alice@example.com")
    for symbol, status in (("NASDAQ:AAPL", 409), ("MSX:BKMB", 409), ("FX:NOPE", 404)):
        r = h.client.post(ALERTS, headers=who, json={"symbol": symbol, "condition": "above", "threshold": "1"})
        assert r.status_code == status, r.text


# ---- email and housekeeping ----------------------------------------------------------------
def test_email_only_when_asked_and_a_failure_is_reported(w, monkeypatch):
    before = len(w.outbox.messages())
    add(w, "above", "98.5")
    w.watcher.run_once()
    assert len(w.outbox.messages()) == before
    s = w.client.patch("/api/v1/me/settings", headers=w.alice, json={"email_notifications": True}).json()
    assert s["email_ready"] is False  # the outbox only writes files
    add(w, "above", "98.5")
    w.watcher.run_once()
    mail = w.outbox.messages()[-1]
    assert mail["to"] == "alice@example.com" and "above 98.5" in mail["subject"]

    def broken(_):
        raise OSError("no mail server")

    monkeypatch.setattr(w.watcher.mailer, "send", broken)
    add(w, "above", "98.5")
    assert w.watcher.run_once() == 1
    assert "could not be sent" in " ".join(n["body"] for n in notes(w)["items"])


def test_old_notifications_are_dropped(w, monkeypatch):
    monkeypatch.setattr(alerts_module, "KEEP", 3)
    for _ in range(5):
        add(w, "above", "98.5")
    assert w.watcher.run_once() == 5
    assert len(notes(w)["items"]) == 3


def test_background_polling_does_not_keep_a_session_alive(w):
    def seen():
        with w.app.state.database.transaction() as db:
            return db.scalar(select(AuthSession.last_seen_at))

    old = utcnow() - timedelta(minutes=30)
    with w.app.state.database.transaction() as db:
        db.execute(update(AuthSession).values(last_seen_at=old))
    assert w.client.get(NOTES, headers={**w.alice, "X-Max-Background": "1"}).status_code == 200
    assert seen() == old
    notes(w)
    assert seen() > old


# ---- TradingView webhook -------------------------------------------------------------------
def message(**kw: object) -> dict:
    now = utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")  # the format TradingView documents for {{timenow}}
    return {"symbol": "BINANCE:BTCUSDT", "price": "46200.5", "time": now, "interval": "60", "message": "Crossed", **kw}


@pytest.fixture
def hook(w) -> str:
    r = w.client.post(HOOK, headers=w.alice)
    assert r.status_code == 201 and r.json()["url"] is None
    return r.json()["path"]


def test_webhook_is_stored_once_and_labelled(w, hook):
    raw = json.dumps(message())
    for expected in ("stored", "duplicate"):
        r = w.client.post(hook, content=raw)
        assert r.status_code == 200 and r.json() == {"status": expected}
    items = notes(w)["items"]
    assert len(items) == 1 and items[0]["kind"] == "tradingview"
    assert items[0]["title"] == "TradingView: BINANCE:BTCUSDT" and items[0]["price"] == "46200.5"
    assert w.client.get(HOOK, headers=w.alice).json()["last_used_at"]


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (b"BTCUSD Greater Than 9000", 422),
        (b"[1]", 422),
        (b"[" * 4000, 422),
        (json.dumps(message(price="NaN")).encode(), 422),
        (json.dumps(message(price="1e999999")).encode(), 422),
        (json.dumps(message(price={"a": 1})).encode(), 422),
        (json.dumps({"symbol": "X"}).encode(), 422),
        (json.dumps(message(time="{{timenow}}")).encode(), 422),
        (json.dumps(message(time="2020-01-01T00:00:00Z")).encode(), 409),
        (json.dumps(message(time="2090-01-01T00:00:00Z")).encode(), 409),
        (json.dumps(message(message="x" * 5000)).encode(), 413),
    ],
)
def test_bad_webhook_messages_are_refused(w, hook, body, status):
    assert w.client.post(hook, content=body).status_code == status
    assert notes(w)["items"] == []


def test_webhook_address_can_be_replaced_and_removed(w, hook):
    new = w.client.post(HOOK, headers=w.alice).json()["path"]
    assert w.client.post(hook, json=message()).status_code == 404
    assert w.client.post(new, json=message()).status_code == 200
    assert w.client.delete(HOOK, headers=w.alice).status_code == 200
    assert w.client.post(new, json=message()).status_code == 404
    assert w.client.post("/api/v1/webhooks/tradingview/guess", json=message()).status_code == 404


def test_webhook_floods_are_limited(w, hook):
    codes = [w.client.post(hook, json=message(message=str(i))).status_code for i in range(61)]
    assert codes[:60] == [200] * 60 and codes[60] == 429


def test_webhook_secret_is_neither_stored_nor_logged(w, hook, caplog):
    with caplog.at_level(logging.DEBUG):
        w.client.post(hook, json=message())
    secret = hook.rsplit("/", 1)[1]
    paths = [getattr(r, "path", "") for r in caplog.records]
    assert "/api/v1/webhooks/tradingview/[hidden]" in paths
    ours = [r for r in caplog.records if r.name.startswith("max_analytics")]
    assert all(secret not in str(r.__dict__) for r in ours)
    with w.app.state.database.engine.connect() as c:
        assert secret not in str(c.exec_driver_sql("select * from webhook_keys").all())
        assert secret not in str(c.exec_driver_sql("select * from audit_log").all())


def test_webhook_does_not_touch_price_alerts(w, hook):
    """TradingView's message is shown, never treated as a price."""
    add(w, "above", "200")
    w.client.post(hook, json=message(price="999"))
    assert w.watcher.run_once() == 0 and only_alert(w)["active"]


def test_public_address_is_shown_when_configured(harness_factory):
    h = harness_factory(providers={}, webhook_public_url="https://max.example/")
    r = h.client.post(HOOK, headers=h.user("alice@example.com")).json()
    assert r["url"] == "https://max.example" + r["path"]


# ---- chart ---------------------------------------------------------------------------------
def test_every_market_except_msx_has_a_tradingview_chart():
    for item in build_catalog():
        chart = chart_for(Instrument(**item))
        assert (chart is None) == item["symbol"].startswith("MSX:"), item["symbol"]


def test_only_tradingview_may_be_framed(h):
    csp = h.client.get("/").headers["content-security-policy"]
    assert "frame-src https://www.tradingview-widget.com;" in csp
    assert "tradingview" not in next(d for d in csp.split("; ") if d.startswith("script-src"))


def test_fired_notification_belongs_to_one_alert(w):
    add(w, "above", "98.5")
    w.watcher.run_once()
    with w.app.state.database.transaction() as db:
        n = db.scalar(select(Notification))
        assert db.get(PriceAlert, n.dedupe_key) is not None
