"""What MAX told a user, and the secret address TradingView can send alerts to."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, DecimalString, UTCDateTime, new_id, utcnow


class Notification(Base):
    __tablename__ = "notifications"
    # the same event can't be stored twice, e.g. when a webhook is sent again
    __table_args__ = (UniqueConstraint("user_id", "dedupe_key", name="uq_notification_user_key"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # price_alert | tradingview
    dedupe_key: Mapped[str] = mapped_column(String(64))
    symbol: Mapped[str | None] = mapped_column(String(60), nullable=True)
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text)
    price: Mapped[Decimal | None] = mapped_column(DecimalString(), nullable=True)
    event_at: Mapped[datetime] = mapped_column(UTCDateTime())  # when it happened in the market
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class WebhookKey(Base):
    """One per user. Only a hash is kept; the address is shown once, when it is created."""

    __tablename__ = "webhook_keys"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    secret_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
