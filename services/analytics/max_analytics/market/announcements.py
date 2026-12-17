"""Company announcements from MSX's public RSS feed."""

from __future__ import annotations

import re
from datetime import datetime
from html import unescape
from zoneinfo import ZoneInfo

from sqlalchemy import select

from ..db import Database
from ..models import CorporateAction, Instrument
from .providers.base import HttpSource, ProviderError

URL = "https://www.msx.om/rss.aspx?t=Circulars"
_TZ = ZoneInfo("Asia/Muscat")
_KINDS: tuple[tuple[str, str], ...] = (
    (r"dividend", "dividend"),
    (r"bonus", "bonus_shares"),
    (r"\bsplit", "split"),
    (r"rights issue", "rights_issue"),
    (r"capital (increase|decrease|reduction)", "capital_change"),
    (r"(de)?listing|transfer", "listing_change"),
    (r"general meeting|\b[ae]gm\b", "meeting"),
)
_SUFFIXES = re.compile(r"\b(saog|saoc|co|company|holding|the)\b|\(.*?\)")


def classify(title: str) -> str:
    return next((kind for pattern, kind in _KINDS if re.search(pattern, title, re.I)), "other")


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _SUFFIXES.sub(" ", text.lower()))


def match_company(title: str, companies: list[Instrument]) -> Instrument | None:
    """The company named in the title; the longest name wins. Very short names are skipped
    because they turn up inside unrelated words."""
    t = _key(title)
    hits = [(len(k), c) for c in companies if len(k := _key(c.name)) >= 6 and k in t]
    return max(hits, key=lambda h: h[0])[1] if hits else None


def parse_feed(xml: str) -> list[dict]:
    if "<rss" not in xml:
        raise ProviderError("MSX announcements: unexpected response format")

    # The feed isn't strictly valid XML, so fields are picked out directly. That also means
    # no XML parser (and none of its entity tricks) ever runs on this outside input.
    def field(item: str, tag: str) -> str:
        m = re.search(rf"<{tag}>(.*?)</{tag}>", item, re.S)
        return " ".join(unescape(m.group(1)).split()) if m else ""

    out = []
    for item in re.findall(r"<item>(.*?)</item>", xml, re.S):
        title, link, published = field(item, "title"), field(item, "Link"), field(item, "pubDate")
        if not title or not link.startswith("https://www.msx.om/") or len(link) > 500:
            continue
        try:
            at = datetime.strptime(published, "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=_TZ)
        except ValueError:
            continue
        out.append({"title": title[:500], "link": link, "published_at": at, "kind": classify(title)})
    return out


def ingest_announcements(database: Database, http: HttpSource | None = None) -> int:
    """Store new announcements; returns how many were new. The link is the identity."""
    items = {i["link"]: i for i in parse_feed((http or HttpSource("MSX announcements")).request("GET", URL).text)}
    with database.transaction() as db:
        known = set(db.scalars(select(CorporateAction.link).where(CorporateAction.link.in_(items))))
        companies = list(db.scalars(select(Instrument).where(Instrument.exchange == "MSX")))
        new = [i for link, i in items.items() if link not in known]
        for i in new:
            company = match_company(i["title"], companies)
            db.add(
                CorporateAction(**i, instrument_id=company.id if company else None, exchange="MSX", source="msx-rss")
            )
    return len(new)
