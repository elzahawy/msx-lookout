"""All models are imported here so Base.metadata is complete (Alembic and tests rely on it)."""

from .alerts import Notification, WebhookKey
from .assistant import ChatMessage, Conversation, JournalEntry
from .auth import AuditLog, AuthSession, EmailToken, RecoveryCode, User
from .base import Base
from .market import Candle, CorporateAction, IngestionRun, Instrument, Quote
from .user_data import PriceAlert, UserSettings, WatchlistItem

__all__ = [
    "AuditLog",
    "AuthSession",
    "Base",
    "Candle",
    "ChatMessage",
    "Conversation",
    "CorporateAction",
    "EmailToken",
    "IngestionRun",
    "Instrument",
    "JournalEntry",
    "Notification",
    "PriceAlert",
    "Quote",
    "RecoveryCode",
    "User",
    "UserSettings",
    "WatchlistItem",
    "WebhookKey",
]
