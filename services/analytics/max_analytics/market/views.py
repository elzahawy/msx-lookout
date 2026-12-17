"""Plain-data views of market data, shared by the API and the assistant so both always
show the same thing."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from .service import MarketDataService
from .sessions import SESSIONS, bar_end


def iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def num(v: Decimal | None) -> str | None:
    return None if v is None else format(v, "f")


def price_view(m: MarketDataService, symbol: str) -> dict:
    """Last available price: the close of the newest finished hourly or daily bar, plus
    bid/ask where the source offers them."""
    with m.database.transaction() as db:
        inst = m.instrument(db, symbol)
    available = m.providers[inst.provider].timeframes
    tf = "1h" if "1h" in available else "1d"
    problem = m.refresh(symbol, tf)
    quote, quote_problem = m.quote(symbol)
    with m.database.transaction() as db:
        newest = [c[-1] for t in {tf, "1d"} if (c := m.candles(db, inst, t, 1))]
        fresh = m.freshness(db, inst, tf)
    session = SESSIONS[inst.session]
    last = max(newest, key=lambda c: bar_end(session, c.timeframe, c.ts), default=None)
    return {
        "symbol": inst.symbol,
        "currency": inst.currency,
        "price": num(last.close) if last else None,
        "price_at": iso(bar_end(session, last.timeframe, last.ts)) if last else None,
        "data_class": last.data_class if last else None,
        "source": inst.provider,
        "bid": num(quote.bid) if quote else None,
        "ask": num(quote.ask) if quote else None,
        "bid_ask_at": iso(quote.received_at) if quote else None,
        "market_open": session.is_open(m.now()),
        "status": fresh.status,
        "warnings": [w for w in (fresh.warning, problem, quote_problem) if w],
        "note": inst.note,
    }
