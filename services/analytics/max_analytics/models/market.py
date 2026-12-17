"""Market data. Shared by all users (not user-owned); written only by ingestion."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, DecimalString, UTCDateTime, new_id, utcnow


class Instrument(Base):
    __tablename__ = "instruments"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    symbol: Mapped[str] = mapped_column(String(40), unique=True)  # e.g. "CRYPTO:BTCUSDT"
    name: Mapped[str] = mapped_column(String(120))
    asset_class: Mapped[str] = mapped_column(String(16), index=True)
    exchange: Mapped[str] = mapped_column(String(40))
    currency: Mapped[str] = mapped_column(String(8))  # quote currency: what the price is measured in
    base_currency: Mapped[str | None] = mapped_column(String(8), nullable=True)
    session: Mapped[str] = mapped_column(String(16))  # key into market.sessions.SESSIONS
    tick_size: Mapped[Decimal] = mapped_column(DecimalString())
    pip_size: Mapped[Decimal | None] = mapped_column(DecimalString(), nullable=True)
    contract_size: Mapped[Decimal] = mapped_column(DecimalString())
    lot_step: Mapped[Decimal] = mapped_column(DecimalString())
    provider: Mapped[str] = mapped_column(String(24))
    provider_symbol: Mapped[str] = mapped_column(String(40))
    # what the provider's answer must say about the instrument, e.g. {"mic_code": "XNGS"}
    provider_expect: Mapped[dict] = mapped_column(JSON, default=dict)
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class Candle(Base):
    """One closed bar. `ts` is the bar's start in UTC. `data_class` says how current the bar
    was when MAX received it: delayed | historical | simulated. MAX has no streaming feed,
    so nothing is ever labelled "live"."""

    __tablename__ = "candles"
    __table_args__ = (UniqueConstraint("instrument_id", "timeframe", "ts", "source", name="uq_candle"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"))
    timeframe: Mapped[str] = mapped_column(String(4))
    ts: Mapped[datetime] = mapped_column(UTCDateTime())
    open: Mapped[Decimal | None] = mapped_column(DecimalString(), nullable=True)  # MSX history has none
    high: Mapped[Decimal] = mapped_column(DecimalString())
    low: Mapped[Decimal] = mapped_column(DecimalString())
    close: Mapped[Decimal] = mapped_column(DecimalString())
    volume: Mapped[Decimal | None] = mapped_column(DecimalString(), nullable=True)
    source: Mapped[str] = mapped_column(String(24))
    data_class: Mapped[str] = mapped_column(String(12))
    flag: Mapped[str | None] = mapped_column(String(24), nullable=True)  # "spike" = unusual move, kept
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Quote(Base):
    """Most recent bid/ask snapshot per instrument (a cache, not history)."""

    __tablename__ = "quotes"

    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), primary_key=True)
    bid: Mapped[Decimal] = mapped_column(DecimalString())
    ask: Mapped[Decimal] = mapped_column(DecimalString())
    source: Mapped[str] = mapped_column(String(24))
    data_class: Mapped[str] = mapped_column(String(12))
    received_at: Mapped[datetime] = mapped_column(UTCDateTime())


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(ForeignKey("instruments.id", ondelete="CASCADE"), index=True)
    timeframe: Mapped[str] = mapped_column(String(4))
    provider: Mapped[str] = mapped_column(String(24))
    started_at: Mapped[datetime] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(12))  # ok | warning | failed
    received: Mapped[int] = mapped_column(Integer, default=0)
    inserted: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    revised: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    missing: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class CorporateAction(Base):
    __tablename__ = "corporate_actions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    instrument_id: Mapped[str | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    exchange: Mapped[str] = mapped_column(String(40))
    published_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(500))
    link: Mapped[str] = mapped_column(String(500), unique=True)
    source: Mapped[str] = mapped_column(String(24))
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
