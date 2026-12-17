"""What the assistant can look up. Every tool is read-only: it can't trade, change settings,
write to the journal or reach the internet.

Each successful call becomes one piece of evidence with an id ([E1], [E2], …) that answers
refer to and the interface shows next to them.
"""

from __future__ import annotations

import ast
import json
import operator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, DivisionByZero, InvalidOperation

from sqlalchemy import or_, select

from ..errors import AppError
from ..market.service import MarketDataService
from ..market.sessions import TIMEFRAMES
from ..market.views import iso, num, price_view
from ..models import CorporateAction, Instrument, JournalEntry, WatchlistItem
from ..quant.analysis import analyse_symbol
from .grounding import numbers_in

MAX_BARS = 60
_TEXT_OR_NULL = {"type": ["string", "null"]}
_SYMBOL = {"type": "string", "description": "Exact MAX symbol from find_instruments, e.g. CRYPTO:BTCUSDT"}
_TIMEFRAME = {"type": "string", "enum": list(TIMEFRAMES)}


def _tool(name: str, description: str, **properties: dict) -> dict:
    return {
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


TOOLS = [
    _tool(
        "find_instruments",
        "Find instruments MAX knows by name, ticker or nickname, with their exact symbols and whether prices are "
        "available. Use it first unless you already have the exact symbol.",
        query={"type": "string"},
    ),
    _tool(
        "get_price",
        "Last finished price of one instrument, with its time, source, freshness and bid/ask where available.",
        symbol=_SYMBOL,
    ),
    _tool(
        "get_analysis",
        "Computed technical analysis: trend, averages, RSI, MACD, Bollinger bands, ATR, volatility, support and "
        "resistance, Fibonacci levels, candlestick patterns, volume, and points for both directions.",
        symbol=_SYMBOL,
        timeframe=_TIMEFRAME,
    ),
    _tool(
        "get_price_history",
        f"Finished bars and a summary of the period: change, high and low. At most {MAX_BARS} bars are listed; the "
        "summary covers the whole period asked for. Dates are YYYY-MM-DD; null means no limit.",
        symbol=_SYMBOL,
        timeframe=_TIMEFRAME,
        start=_TEXT_OR_NULL,
        end=_TEXT_OR_NULL,
    ),
    _tool(
        "search_announcements",
        "Search Muscat Stock Exchange announcements stored by MAX: dividends, listings, capital changes, meetings. "
        "Titles only; the documents themselves are not stored. Either argument may be null.",
        words=_TEXT_OR_NULL,
        symbol=_TEXT_OR_NULL,
    ),
    _tool("get_watchlist", "The user's own watchlist with their notes. Use it only when the question is about it."),
    _tool(
        "search_journal",
        "The user's own decision journal. Use it only when the question is about their past notes or decisions.",
        words=_TEXT_OR_NULL,
    ),
    _tool(
        "calculate",
        "Exact arithmetic on numbers you already have from other tools or the question: + - * / and brackets, e.g. "
        "(105.2 - 98.4) / 98.4 * 100. Use it for every figure you would otherwise work out yourself.",
        expression={"type": "string"},
    ),
]


@dataclass(frozen=True)
class Evidence:
    id: str
    tool: str
    title: str
    result: dict | list

    def as_json(self) -> str:
        return json.dumps({"evidence_id": self.id, "data": self.result}, ensure_ascii=False, separators=(",", ":"))


class ToolError(Exception):
    """Told to the model, so it can correct the call or say that the data is missing."""


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_CONSTANTS = {Decimal(n) for n in (*range(11), 12, 100, 252, 365, 1000)}


class Toolbox:
    """Runs tool calls for one question of one user and collects the evidence."""

    def __init__(self, market: MarketDataService, user_id: str, question: str) -> None:
        self.market = market
        self.user_id = user_id
        self.question = question
        self.evidence: list[Evidence] = []

    def run(self, name: str, args: dict) -> Evidence:
        handler = getattr(self, f"_t_{name}", None)
        spec = next((t for t in TOOLS if t["name"] == name), None)
        if handler is None or spec is None:
            raise ToolError(f"there is no tool called {name}")
        allowed = spec["input_schema"]["properties"]
        if set(args) != set(allowed) or any(not isinstance(v, str | None) or len(v or "") > 300 for v in args.values()):
            raise ToolError("the arguments don't match the tool's description")
        try:
            title, result = handler(**args)
        except AppError as e:
            raise ToolError(e.message) from e
        found = Evidence(f"E{len(self.evidence) + 1}", name, title, result)
        self.evidence.append(found)
        return found

    @property
    def evidence_text(self) -> str:
        return "\n".join(json.dumps(e.result, ensure_ascii=False) for e in self.evidence)

    # ---- market ------------------------------------------------------------------------
    def _t_find_instruments(self, query: str) -> tuple[str, list]:
        q = query.strip().lower()
        if not q:
            raise ToolError("give a name or ticker to search for")
        with self.market.database.transaction() as db:
            rows = list(db.scalars(select(Instrument).where(Instrument.active).order_by(Instrument.symbol)))
        words = q.split()
        hits = [i for i in rows if all(w in " ".join((i.symbol, i.name, *i.aliases)).lower() for w in words)]
        return f"Search: {query}", [
            {
                "symbol": i.symbol,
                "name": i.name,
                "type": i.asset_class,
                "currency": i.currency,
                "prices": self.market.source_problem(i.provider) or "available",
                "timeframes": [tf for tf in TIMEFRAMES if self._has(i, tf)],
                "note": i.note,
            }
            for i in hits[:12]
        ]

    def _has(self, i: Instrument, tf: str) -> bool:
        try:
            self.market.fetch_timeframe(i, tf)
        except AppError:
            return False
        return True

    def _t_get_price(self, symbol: str) -> tuple[str, dict]:
        r = price_view(self.market, symbol)
        return f"Price of {r['symbol']}", r

    def _t_get_analysis(self, symbol: str, timeframe: str) -> tuple[str, dict]:
        r = analyse_symbol(self.market, symbol, timeframe)
        return f"Analysis of {r['symbol']} ({timeframe})", r

    def _t_get_price_history(self, symbol: str, timeframe: str, start: str | None, end: str | None) -> tuple[str, dict]:
        first, last = _day(start), _day(end)
        last = last + timedelta(days=1) if last else None  # the end date itself is included
        problem = self.market.refresh(symbol, timeframe)
        with self.market.database.transaction() as db:
            inst = self.market.instrument(db, symbol)
            bars = self.market.candles(db, inst, timeframe, 5000, first, last)
            fresh = self.market.freshness(db, inst, timeframe)
        out: dict = {
            "symbol": inst.symbol,
            "currency": inst.currency,
            "timeframe": timeframe,
            "source": inst.provider,
            "status": fresh.status,
            "warnings": [w for w in (fresh.warning, problem) if w],
            "bars_in_period": len(bars),
        }
        if bars:
            top, bottom = max(bars, key=lambda b: b.high), min(bars, key=lambda b: b.low)
            change = (bars[-1].close / bars[0].close - 1) * 100
            out["summary"] = {
                "first_bar": iso(bars[0].ts),
                "last_bar": iso(bars[-1].ts),
                "first_close": num(bars[0].close),
                "last_close": num(bars[-1].close),
                "change_pct_close_to_close": float(round(change, 2)),
                "highest": num(top.high),
                "highest_on": iso(top.ts),
                "lowest": num(bottom.low),
                "lowest_on": iso(bottom.ts),
            }
            out["bars"] = [
                {"ts": iso(b.ts), "o": num(b.open), "h": num(b.high), "l": num(b.low), "c": num(b.close)}
                for b in bars[-MAX_BARS:]
            ]
            out["bars_listed"] = len(out["bars"])
        return f"Prices of {inst.symbol} ({timeframe})", out

    def _t_search_announcements(self, words: str | None, symbol: str | None) -> tuple[str, dict]:
        q = select(CorporateAction, Instrument.symbol).outerjoin(
            Instrument, Instrument.id == CorporateAction.instrument_id
        )
        with self.market.database.transaction() as db:
            if symbol:
                q = q.where(CorporateAction.instrument_id == self.market.instrument(db, symbol).id)
            for w in (words or "").split()[:6]:
                q = q.where(
                    or_(
                        CorporateAction.title.icontains(w, autoescape=True),
                        CorporateAction.kind.icontains(w, autoescape=True),
                    )
                )
            rows = db.execute(q.order_by(CorporateAction.published_at.desc()).limit(20)).all()
        return "MSX announcements", {
            "note": "Titles come from the exchange's public feed. Only announcements MAX has downloaded are searched.",
            "found": [
                {
                    "published_at": iso(a.published_at),
                    "company": sym,
                    "kind": a.kind,
                    "title": a.title,
                    "link": a.link,
                }
                for a, sym in rows
            ],
        }

    # ---- the user's own notes ----------------------------------------------------------
    def _t_get_watchlist(self) -> tuple[str, list]:
        with self.market.database.transaction() as db:
            rows = db.scalars(select(WatchlistItem).where(WatchlistItem.user_id == self.user_id))
            return "Your watchlist", [{"symbol": w.symbol, "note": w.note} for w in rows]

    def _t_search_journal(self, words: str | None) -> tuple[str, list]:
        q = select(JournalEntry).where(JournalEntry.user_id == self.user_id)
        for w in (words or "").split()[:6]:
            q = q.where(
                or_(
                    JournalEntry.title.icontains(w, autoescape=True),
                    JournalEntry.body.icontains(w, autoescape=True),
                    JournalEntry.symbol.icontains(w, autoescape=True),
                )
            )
        with self.market.database.transaction() as db:
            rows = db.scalars(q.order_by(JournalEntry.created_at.desc()).limit(10))
            return "Your journal", [
                {"written_at": iso(j.created_at), "symbol": j.symbol, "title": j.title, "text": j.body[:2000]}
                for j in rows
            ]

    # ---- arithmetic --------------------------------------------------------------------
    def _t_calculate(self, expression: str) -> tuple[str, dict]:
        known = numbers_in(self.evidence_text) | numbers_in(self.question) | _CONSTANTS
        try:
            result = _evaluate(ast.parse(expression, mode="eval").body, known)
            shown = format(round(result, 8).normalize(), "f")
        except (SyntaxError, ValueError, RecursionError, MemoryError) as e:
            raise ToolError("only numbers, + - * / and brackets are allowed") from e
        except (DivisionByZero, InvalidOperation) as e:
            raise ToolError("that calculation has no result") from e
        # the expression is left out of the evidence: only the result is something MAX vouches for
        return f"Calculation: {expression}", {"result": shown}


def _evaluate(node: ast.AST, known: set[Decimal]) -> Decimal:
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        value = Decimal(str(node.value))
        if value not in known:
            # otherwise an invented price could be passed through here and come out "verified"
            raise ToolError(f"{node.value} is not in the data looked up so far; use the exact figure from a tool")
        return value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_evaluate(node.operand, known)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_evaluate(node.left, known), _evaluate(node.right, known))
    raise ValueError("unsupported expression")


def _day(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        d = date.fromisoformat(text)
    except ValueError as e:
        raise ToolError("dates must look like 2026-12-17") from e
    if not 1970 < d.year < 2200:
        raise ToolError("dates must be between 1971 and 2199")
    return datetime(d.year, d.month, d.day, tzinfo=UTC)
