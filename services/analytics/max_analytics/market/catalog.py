"""The instruments MAX knows about, and how to fetch each one.

Vendor symbols for Twelve Data were checked against its public reference lists on
2026-12-17. It lists no S&P 500, Nasdaq 100 or Dow index, so SPY (a fund) is offered
instead and labelled as a fund. Contract sizes are the usual market conventions and are
used only for paper trading.
"""

from __future__ import annotations

import json
from decimal import Decimal as D
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Instrument


def _crypto(code: str, name: str, tick: str, lot: str) -> dict:
    return {
        "symbol": f"CRYPTO:{code}USDT",
        "name": f"{name} / Tether",
        "asset_class": "crypto",
        "exchange": "Binance",
        "currency": "USDT",
        "base_currency": code,
        "session": "24x7",
        "tick_size": D(tick),
        "lot_step": D(lot),
        "provider": "binance",
        "provider_symbol": f"{code}USDT",
        "aliases": [name.lower(), code.lower(), f"{code}/USD".lower()],
        "note": "Priced in Tether (USDT), not US dollars.",
    }


def _fx(pair: str) -> dict:
    base, quote = pair[:3], pair[3:]
    pip = D("0.01") if quote == "JPY" else D("0.0001")
    return {
        "symbol": f"FX:{pair}",
        "name": f"{base} / {quote}",
        "asset_class": "forex",
        "exchange": "Reference rate",
        "currency": quote,
        "base_currency": base,
        "session": "ECB",
        "tick_size": pip / 10,
        "pip_size": pip,
        "contract_size": D(100_000),
        "lot_step": D("0.01"),
        "provider": "ecb",
        "provider_symbol": f"{base}/{quote}",
        "aliases": [f"{base}/{quote}".lower()],
        "note": "ECB daily reference rate: one value per working day, not a tradable price.",
    }


def _vendor(symbol: str, name: str, cls: str, exchange: str, ccy: str, session: str, code: str, **kw: object) -> dict:
    return {
        "symbol": symbol,
        "name": name,
        "asset_class": cls,
        "exchange": exchange,
        "currency": ccy,
        "session": session,
        "tick_size": D("0.01"),
        "lot_step": D("1"),
        "provider": "twelvedata",
        "provider_symbol": code,
        **kw,
    }


def _stock(ticker: str, name: str, alias: str) -> dict:
    return _vendor(
        f"NASDAQ:{ticker}",
        name,
        "equity",
        "NASDAQ",
        "USD",
        "US",
        ticker,
        provider_expect={"mic_code": "XNGS", "currency": "USD"},
        aliases=[alias],
    )


def _index(code: str, name: str, exchange: str, mic: str, ccy: str, session: str, alias: str) -> dict:
    return _vendor(
        f"INDEX:{code}",
        name,
        "index",
        exchange,
        ccy,
        session,
        code,
        provider_expect={"mic_code": mic, "currency": ccy},
        aliases=[alias],
    )


def _msx() -> list[dict]:
    rows = json.loads((Path(__file__).parent / "msx_companies.json").read_text(encoding="utf-8"))
    return [
        {
            "symbol": f"MSX:{r['ticker']}",
            "name": r["name"],
            "asset_class": "equity",
            "exchange": "MSX",
            "currency": "OMR",
            "session": "MSX",
            "tick_size": D("0.001"),
            "lot_step": D("1"),
            "provider": "msx",
            "provider_symbol": r["ticker"],
            "aliases": [],
            "note": r["sector"],
        }
        for r in rows
    ]


def build_catalog(include_simulated: bool = False) -> list[dict]:
    items = [
        _crypto("BTC", "Bitcoin", "0.01", "0.00001"),
        _crypto("ETH", "Ethereum", "0.01", "0.0001"),
        _crypto("SOL", "Solana", "0.01", "0.001"),
        _crypto("BNB", "BNB", "0.1", "0.001"),
        _crypto("XRP", "XRP", "0.0001", "0.1"),
        *(_fx(p) for p in ("EURUSD", "GBPUSD", "USDJPY", "USDCHF", "AUDUSD", "USDCAD", "EURGBP", "EURJPY")),
        _vendor(
            "METAL:XAUUSD", "Gold spot", "metal", "OTC", "USD", "24x5", "XAU/USD",
            base_currency="XAU", pip_size=D("0.01"), contract_size=D(100), lot_step=D("0.01"), aliases=["gold"],
        ),
        _vendor(
            "METAL:XAGUSD", "Silver spot", "metal", "OTC", "USD", "24x5", "XAG/USD",
            base_currency="XAG", pip_size=D("0.01"), contract_size=D(5000), lot_step=D("0.01"), tick_size=D("0.001"),
            aliases=["silver"],
        ),
        _vendor(
            "COMMODITY:WTI", "Crude oil WTI spot", "commodity", "OTC", "USD", "24x5", "WTI/USD",
            contract_size=D(1000), lot_step=D("0.01"), aliases=["oil", "crude", "wti"],
        ),
        _vendor(
            "COMMODITY:BRENT", "Brent crude spot", "commodity", "OTC", "USD", "24x5", "XBR/USD",
            contract_size=D(1000), lot_step=D("0.01"), aliases=["brent"],
        ),
        _index("FTSE", "FTSE 100", "LSE", "XLON", "GBP", "LSE", "ftse 100"),
        _index("GDAXI", "DAX", "XETR", "XETR", "EUR", "XETRA", "dax"),
        _index("N225", "Nikkei 225", "JPX", "XJPX", "JPY", "TSE", "nikkei"),
        _index("HSI", "Hang Seng Index", "HKEX", "XHKG", "HKD", "HKEX", "hang seng"),
        _vendor(
            "NYSE:SPY", "SPDR S&P 500 ETF (fund)", "etf", "NYSE Arca", "USD", "US", "SPY",
            provider_expect={"mic_code": "ARCX", "currency": "USD"}, aliases=["s&p 500", "sp500"],
            note="A fund that tracks the S&P 500. Its price is not the index level.",
        ),
        _stock("AAPL", "Apple Inc.", "apple"),
        _stock("MSFT", "Microsoft Corporation", "microsoft"),
        _stock("NVDA", "NVIDIA Corporation", "nvidia"),
        _stock("AMZN", "Amazon.com Inc.", "amazon"),
        _stock("GOOGL", "Alphabet Inc. Class A", "google"),
        *_msx(),
    ]  # fmt: skip
    if include_simulated:
        for code, session in (("DEMO", "24x7"), ("DEMOEQ", "US")):
            items.append(
                {
                    "symbol": f"SIM:{code}",
                    "name": f"Simulated instrument {code} (not real)",
                    "asset_class": "simulated",
                    "exchange": "SIM",
                    "currency": "USD",
                    "session": session,
                    "tick_size": D("0.0001"),
                    "lot_step": D("1"),
                    "provider": "simulated",
                    "provider_symbol": code,
                    "note": "Made-up prices for testing.",
                }
            )
    return items


def sync_catalog(db: Session, include_simulated: bool = False) -> int:
    """Add or update built-in instruments. Never deletes, and never re-activates one an
    operator switched off. Returns how many were added."""
    known = {i.symbol: i for i in db.scalars(select(Instrument))}
    added = 0
    for item in build_catalog(include_simulated):
        item = {"contract_size": D(1), **item}
        if row := known.get(item["symbol"]):
            for k, v in item.items():
                if getattr(row, k) != v:
                    setattr(row, k, v)
        else:
            db.add(Instrument(**item))
            added += 1
    return added
