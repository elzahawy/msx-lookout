"""All models are imported here so Base.metadata is complete (Alembic and tests rely on it)."""

from .auth import AuditLog, AuthSession, EmailToken, RecoveryCode, User
from .base import Base
from .user_data import PriceAlert, UserSettings, WatchlistItem

__all__ = [
    "AuditLog",
    "AuthSession",
    "Base",
    "EmailToken",
    "PriceAlert",
    "RecoveryCode",
    "User",
    "UserSettings",
    "WatchlistItem",
]
