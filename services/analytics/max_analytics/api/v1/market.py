"""Market data. Every answer says where a price came from, when, and whether it's current."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...deps import get_db, get_meta, get_user, require_admin
from ...errors import AppError
from ...market.service import MarketDataService
from ...market.sessions import SESSIONS
from ...market.tradingview import chart_for
from ...market.views import iso, num, price_view
from ...models import Candle, CorporateAction, IngestionRun, Instrument, User
from ...quant.analysis import analyse_symbol
from ...quant.overview import overview as market_overview
from ...services import audit
from ...services.audit import RequestMeta

router = APIRouter(prefix="/market", tags=["market"], dependencies=[Depends(get_user)])


def get_market(request: Request) -> MarketDataService:
    return request.app.state.market


def _utc(d: datetime | None) -> datetime | None:
    """Times without a timezone are taken as UTC."""
    if d is None:
        return None
    if not 1970 < d.year < 2200:
        raise AppError(422, "invalid_range", "dates must be between 1971 and 2199")
    return d.replace(tzinfo=UTC) if d.tzinfo is None else d.astimezone(UTC)


def instrument_view(i: Instrument, m: MarketDataService) -> dict:
    return {
        "symbol": i.symbol,
        "name": i.name,
        "asset_class": i.asset_class,
        "exchange": i.exchange,
        "currency": i.currency,
        "tick_size": num(i.tick_size),
        "pip_size": num(i.pip_size),
        "contract_size": num(i.contract_size),
        "lot_step": num(i.lot_step),
        "source": i.provider,
        "source_problem": m.source_problem(i.provider),
        "note": i.note,
        "tradingview": chart_for(i),
        "market_open": SESSIONS[i.session].is_open(m.now()),
    }


def candle_view(c: Candle) -> dict:
    return {
        "ts": iso(c.ts),
        "open": num(c.open),
        "high": num(c.high),
        "low": num(c.low),
        "close": num(c.close),
        "volume": num(c.volume),
        "data_class": c.data_class,
        "flag": c.flag,
    }


def run_view(r: IngestionRun) -> dict:
    return {
        "id": r.id,
        "timeframe": r.timeframe,
        "source": r.provider,
        "status": r.status,
        "started_at": iso(r.started_at),
        "finished_at": iso(r.finished_at),
        **{k: getattr(r, k) for k in ("received", "inserted", "duplicates", "revised", "rejected", "missing")},
        "error": r.error,
        "details": r.details,
    }


@router.get("/sources")
def sources(m: MarketDataService = Depends(get_market)):
    return [
        {
            "name": p.name,
            "label": p.label,
            "timeframes": list(p.timeframes),
            "terms": p.terms,
            "simulated": p.simulated,
            "available": m.source_problem(p.name) is None,
            "problem": m.source_problem(p.name),
        }
        for p in m.providers.values()
    ]


@router.get("/instruments")
def instruments(
    q: str | None = Query(default=None, max_length=60),
    asset_class: str | None = Query(default=None, max_length=16),
    db: Session = Depends(get_db, scope="function"),
    m: MarketDataService = Depends(get_market),
):
    query = select(Instrument).where(Instrument.active).order_by(Instrument.symbol)
    if asset_class:
        query = query.where(Instrument.asset_class == asset_class)
    # leftover demo instruments stay hidden once simulated data is switched off
    hidden = [p.name for p in m.providers.values() if p.simulated and p.unavailable_reason]
    rows = [i for i in db.scalars(query) if i.provider not in hidden]
    if q and (needle := q.strip().lower()):
        rows = [i for i in rows if any(needle in t for t in (i.symbol.lower(), i.name.lower(), *i.aliases))]
    return [instrument_view(i, m) for i in rows]


@router.get("/candles")
def candles(
    symbol: str = Query(max_length=40),
    timeframe: str = Query(default="1d", max_length=4),
    limit: int = Query(default=300, ge=1, le=5000),
    start: datetime | None = None,
    end: datetime | None = None,
    m: MarketDataService = Depends(get_market),
):
    """Stored bars, after fetching any newer ones that are due. If the source is down you
    still get the stored bars, together with a warning."""
    problem = m.refresh(symbol, timeframe)
    with m.database.transaction() as db:
        inst = m.instrument(db, symbol)
        bars = m.candles(db, inst, timeframe, limit, _utc(start), _utc(end))
        fresh = m.freshness(db, inst, timeframe)
    return {
        "symbol": inst.symbol,
        "timeframe": timeframe,
        "currency": inst.currency,
        "source": inst.provider,
        "status": fresh.status,
        "last_bar": iso(fresh.last_bar),
        "warnings": [w for w in (fresh.warning, problem) if w],
        "note": inst.note,
        "candles": [candle_view(c) for c in bars],
    }


@router.get("/price")
def price(symbol: str = Query(max_length=40), m: MarketDataService = Depends(get_market)):
    """Last available price: the close of the newest stored daily or hourly bar, plus
    bid/ask where the source offers them."""
    return price_view(m, symbol)


@router.get("/analysis")
def analysis(
    symbol: str = Query(max_length=40),
    timeframe: str = Query(default="1d", max_length=4),
    m: MarketDataService = Depends(get_market),
):
    """Indicators, levels and the case for each direction. Not a signal or a prediction."""
    return analyse_symbol(m, symbol, timeframe)


@router.get("/announcements")
def announcements(
    symbol: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db, scope="function"),
    m: MarketDataService = Depends(get_market),
):
    q = (
        select(CorporateAction, Instrument.symbol)
        .outerjoin(Instrument, Instrument.id == CorporateAction.instrument_id)
        .order_by(CorporateAction.published_at.desc())
        .limit(limit)
    )
    if symbol:
        q = q.where(CorporateAction.instrument_id == m.instrument(db, symbol).id)
    return [
        {
            "symbol": sym,
            "kind": a.kind,
            "title": a.title,
            "link": a.link,
            "published_at": iso(a.published_at),
            "source": a.source,
        }
        for a, sym in db.execute(q)
    ]


class IngestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(max_length=40)
    timeframe: str = Field(max_length=4)
    start: datetime | None = None
    end: datetime | None = None


@router.post("/ingest")
def ingest(
    body: IngestIn,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db, scope="function"),
    meta: RequestMeta = Depends(get_meta),
    m: MarketDataService = Depends(get_market),
):
    run = m.ingest(body.symbol, body.timeframe, _utc(body.start), _utc(body.end))
    audit.record(db, "market.ingest", user_id=admin.id, meta=meta, symbol=body.symbol, status=run.status)
    return run_view(run)


@router.get("/ingestion-runs")
def ingestion_runs(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db, scope="function"),
    status: str | None = Query(default=None, max_length=12),
    limit: int = Query(default=50, ge=1, le=500),
):
    q = (
        select(IngestionRun, Instrument.symbol)
        .join(Instrument, Instrument.id == IngestionRun.instrument_id)
        .order_by(IngestionRun.id.desc())
        .limit(limit)
    )
    if status:
        q = q.where(IngestionRun.status == status)
    return [{"symbol": sym, **run_view(r)} for r, sym in db.execute(q)]


@router.get("/overview")
def overview(user: User = Depends(get_user), m: MarketDataService = Depends(get_market)):
    """Your watchlist and the main markets at a glance, from the analysis engine. No AI."""
    return market_overview(m, user.id)
