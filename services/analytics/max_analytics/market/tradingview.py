"""Which TradingView chart shows the same market as a MAX instrument.

Each symbol was opened in TradingView's free chart on 2026-12-17 and showed prices. The
Muscat exchange isn't offered there, so MSX shares have none. TradingView's prices come from
other venues than MAX's and are never used in MAX's own calculations.
"""

from __future__ import annotations

from ..models import Instrument

_FIXED = {
    "METAL:XAUUSD": ("OANDA:XAUUSD", None),
    "METAL:XAGUSD": ("OANDA:XAGUSD", None),
    "COMMODITY:WTI": ("TVC:USOIL", None),
    "COMMODITY:BRENT": ("TVC:UKOIL", None),
    "INDEX:FTSE": ("CAPITALCOM:UK100", "A broker's version of the index, not the official level."),
    "INDEX:GDAXI": ("XETR:DAX", None),
    "INDEX:N225": ("OANDA:JP225USD", "A broker's version of the index, not the official level."),
    "INDEX:HSI": ("HSI:HSI", None),
    "NYSE:SPY": ("AMEX:SPY", None),
}


def chart_for(inst: Instrument) -> dict[str, str | None] | None:
    if inst.symbol in _FIXED:
        symbol, note = _FIXED[inst.symbol]
        return {"symbol": symbol, "note": note}
    if inst.provider == "binance":
        return {"symbol": f"BINANCE:{inst.provider_symbol}", "note": None}
    if inst.symbol.startswith(("FX:", "NASDAQ:")):
        return {"symbol": inst.symbol, "note": None}
    return None
