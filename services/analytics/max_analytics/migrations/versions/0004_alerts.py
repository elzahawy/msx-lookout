"""price alerts that fire, notifications, TradingView webhook keys

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from max_analytics.models.base import DecimalString, UTCDateTime

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_NEW = (
    ("fired_price", DecimalString(64)),
    ("fired_price_at", UTCDateTime()),
    ("checked_at", UTCDateTime()),
    ("problem", sa.String(300)),
)


def upgrade() -> None:
    for name, kind in _NEW:
        op.add_column("price_alerts", sa.Column(name, kind, nullable=True))
    op.create_table(
        "notifications",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.String(32), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("dedupe_key", sa.String(64), nullable=False),
        sa.Column("symbol", sa.String(60), nullable=True),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("price", DecimalString(64), nullable=True),
        sa.Column("event_at", UTCDateTime(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("read_at", UTCDateTime(), nullable=True),
        sa.UniqueConstraint("user_id", "dedupe_key", name="uq_notification_user_key"),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])
    op.create_table(
        "webhook_keys",
        sa.Column("user_id", sa.String(32), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("secret_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("last_used_at", UTCDateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("webhook_keys")
    op.drop_table("notifications")
    for name, _ in _NEW:
        op.drop_column("price_alerts", name)
