"""A quick look across several markets, built from the analysis engine alone (no AI, no cost).

It is the free briefing in the MAX tab, and the list of markets the AI briefing looks at.
"""

from __future__ import annotations

import logging

from sqlalchemy import select

from ..errors import AppError
from ..market.service import MarketDataService
from ..models import Instrument, WatchlistItem
from .analysis import analyse_symbol

log = logging.getLogger("max_analytics.overview")

DEFAULTS = ("CRYPTO:BTCUSDT", "CRYPTO:ETHUSDT", "METAL:XAUUSD", "FX:EURUSD", "FX:GBPUSD", "FX:USDJPY")
MOST = 8


def overview_symbols(market: MarketDataService, user_id: str) -> list[str]:
    """The user's watchlist first, then the usual big markets; only ones MAX has prices for."""
    with market.database.transaction() as db:
        mine = list(db.scalars(select(WatchlistItem.symbol).where(WatchlistItem.user_id == user_id)))
        known = {i.symbol: i for i in db.scalars(select(Instrument).where(Instrument.active))}
    out: list[str] = []
    for s in (*mine, *DEFAULTS):
        inst = known.get(s)
        usable = inst is not None and inst.provider in market.providers and not market.source_problem(inst.provider)
        if usable and s not in out:
            out.append(s)
    return out[:MOST]


def overview(market: MarketDataService, user_id: str) -> list[dict]:
    rows = []
    for symbol in overview_symbols(market, user_id):
        try:
            a = analyse_symbol(market, symbol, "1d")
        except AppError:
            continue
        except Exception:  # noqa: BLE001 - one market failing must not hide the others
            log.exception("overview failed", extra={"symbol": symbol})
            continue
        row = {"symbol": a["symbol"], "name": a["name"], "currency": a["currency"], "ok": a["ok"]}
        if a["ok"]:
            row |= {
                "last_close": a["last_close"],
                "closed_at": a["last_bar_closed_at"],
                "change_pct": a["change_pct"].get("1_bars"),
                "change_pct_20": a["change_pct"].get("20_bars"),
                "trend": a["trend"]["direction"],
                "rsi_14": a["rsi_14"],
                "status": a["status"],
                "warnings": a["warnings"],
            }
        rows.append(row)
    return rows
