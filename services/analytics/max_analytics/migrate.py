"""Schema migrations (Alembic), run programmatically so the service can upgrade its own
database on start-up and tests use exactly the same migrations as production."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def alembic_config(engine: Engine) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.attributes["engine"] = engine
    return cfg


def upgrade_to_head(engine: Engine) -> None:
    command.upgrade(alembic_config(engine), "head")


def check_models_match(engine: Engine) -> None:
    """Raises if the ORM models differ from the migrated schema (a missing migration)."""
    command.check(alembic_config(engine))
