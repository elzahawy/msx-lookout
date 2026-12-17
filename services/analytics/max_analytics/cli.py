"""Operator commands.

python -m max_analytics.cli migrate
python -m max_analytics.cli create-admin you@example.com      (prompts for a password)
python -m max_analytics.cli backup [--out PATH]
python -m max_analytics.cli ingest CRYPTO:BTCUSDT 1d [--start 2024-01-01] [--end 2025-01-01]
python -m max_analytics.cli announcements
"""

from __future__ import annotations

import argparse
import getpass
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from .config import get_settings
from .db import Database, make_engine
from .errors import AppError
from .market.announcements import ingest_announcements
from .market.catalog import sync_catalog
from .market.providers import ProviderError, build_providers
from .market.service import MarketDataService
from .migrate import upgrade_to_head
from .models import User, UserSettings
from .models.base import utcnow
from .security import passwords
from .services import audit
from .services.auth import normalize_email


def _db() -> Database:
    return Database(make_engine(get_settings().resolved_database_url))


def cmd_migrate(_: argparse.Namespace) -> int:
    upgrade_to_head(_db().engine)
    print("database is at the latest schema")
    return 0


def cmd_create_admin(args: argparse.Namespace) -> int:
    email = normalize_email(args.email)
    password = sys.stdin.readline().rstrip("\n") if args.password_stdin else getpass.getpass("New admin password: ")
    passwords.check_policy(password, email)
    db = _db()
    upgrade_to_head(db.engine)
    with db.transaction() as s:
        user = s.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(email=email, password_hash=passwords.hash_password(password))
            s.add(user)
            s.flush()
            s.add(UserSettings(user_id=user.id))
        else:
            user.password_hash = passwords.hash_password(password)
        user.role = "admin"
        user.email_verified_at = user.email_verified_at or utcnow()  # operator-created: trusted address
        audit.record(s, "user.admin_created_cli", user_id=user.id, actor_id=None)
    print(f"admin ready: {email}")
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    settings = get_settings()
    url = settings.resolved_database_url
    if not url.startswith("sqlite:///"):
        print("backup command supports the SQLite database only", file=sys.stderr)
        return 2
    src_path = Path(url.removeprefix("sqlite:///"))
    out = Path(args.out) if args.out else settings.data_dir / "backups" / f"max-{utcnow():%Y%m%dT%H%M%SZ}.db"
    out.parent.mkdir(parents=True, exist_ok=True)
    # SQLite online backup API: consistent copy even while the service is running
    with sqlite3.connect(src_path) as src, sqlite3.connect(out) as dst:
        src.backup(dst)
    with sqlite3.connect(out) as check:
        ok = check.execute("PRAGMA integrity_check").fetchone()[0]
    if ok != "ok":
        print(f"backup written but integrity check failed: {ok}", file=sys.stderr)
        return 1
    print(f"backup written and verified: {out}")
    return 0


def _market_db() -> Database:
    db = _db()
    upgrade_to_head(db.engine)
    with db.transaction() as s:
        sync_catalog(s, include_simulated=get_settings().enable_simulated_data)
    return db


def cmd_ingest(args: argparse.Namespace) -> int:
    market = MarketDataService(_market_db(), build_providers(get_settings()))
    try:
        run = market.ingest(args.symbol, args.timeframe, args.start, args.end)
    except AppError as e:
        print(e.message, file=sys.stderr)
        return 2
    print(
        f"{run.status}: {run.inserted} new, {run.duplicates} already stored, {run.revised} corrected, "
        f"{run.rejected} rejected, {run.missing} missing"
    )
    if run.error:
        print(run.error, file=sys.stderr)
    return 1 if run.status == "failed" else 0


def cmd_announcements(_: argparse.Namespace) -> int:
    try:
        print(f"{ingest_announcements(_market_db())} new announcements")
    except ProviderError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


def _day(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="max_analytics.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate").set_defaults(fn=cmd_migrate)
    a = sub.add_parser("create-admin")
    a.add_argument("email")
    a.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    a.set_defaults(fn=cmd_create_admin)
    b = sub.add_parser("backup")
    b.add_argument("--out")
    b.set_defaults(fn=cmd_backup)
    i = sub.add_parser("ingest")
    i.add_argument("symbol")
    i.add_argument("timeframe")
    i.add_argument("--start", type=_day)
    i.add_argument("--end", type=_day)
    i.set_defaults(fn=cmd_ingest)
    sub.add_parser("announcements").set_defaults(fn=cmd_announcements)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
