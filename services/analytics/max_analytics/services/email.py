"""Outbound email.

- OutboxMailer (development/test only): writes each message as a JSON file in
  data_dir/outbox so links can be opened locally. It is clearly labelled and refused in
  production by config validation.
- SmtpMailer: real delivery over SMTP with STARTTLS.
"""

from __future__ import annotations

import itertools
import json
import logging
import smtplib
import ssl
import time
from dataclasses import asdict, dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol

from ..config import Settings
from ..models.base import new_id, utcnow

log = logging.getLogger("max_analytics.email")
_SEQ = itertools.count()


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str


class Mailer(Protocol):
    def send(self, message: OutgoingEmail) -> None: ...


class OutboxMailer:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def send(self, message: OutgoingEmail) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        # nanosecond timestamp + process-wide counter: files sort in send order even when
        # two messages land in the same clock tick
        path = self.directory / f"{time.time_ns():020d}-{next(_SEQ):08d}-{new_id()[:6]}.json"
        payload = {"_notice": "DEVELOPMENT OUTBOX - not delivered", "at": utcnow().isoformat(), **asdict(message)}
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        log.info("email written to dev outbox", extra={"subject": message.subject, "file": path.name})

    def messages(self) -> list[dict]:
        if not self.directory.exists():
            return []
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.directory.glob("*.json"))]


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        if not settings.smtp_host:
            raise ValueError("MAX_SMTP_HOST is required for the smtp email backend")
        self.s = settings

    def send(self, message: OutgoingEmail) -> None:
        msg = EmailMessage()
        msg["From"] = self.s.email_from
        msg["To"] = message.to
        msg["Subject"] = message.subject
        msg.set_content(message.text)
        with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=20) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if self.s.smtp_username and self.s.smtp_password:
                smtp.login(self.s.smtp_username, self.s.smtp_password.get_secret_value())
            smtp.send_message(msg)


def make_mailer(settings: Settings) -> Mailer:
    if settings.email_backend == "smtp":
        return SmtpMailer(settings)
    return OutboxMailer(settings.data_dir / "outbox")
