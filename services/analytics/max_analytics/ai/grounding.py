"""Checks an answer against the data it claims to describe.

Every number in the answer must appear in the data MAX looked up for it (allowing rounding)
or in the user's own question, and every [E1]-style reference must exist.

What this can't catch: a real number attached to the wrong thing, or a wrong statement
without numbers. The interface says so next to the result.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_ARABIC = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬−–", "0123456789.,--")
_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_IGNORE = re.compile(
    r"\[E\d+(?:\s*,\s*E\d+)*\]"  # references
    r"|\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)?"  # dates
    r"|\b\d{1,2}:\d{2}(?::\d{2})?\b"  # times
    r"|\b(?:1|4|5|15|30)(?:m|h|d|w)\b"  # chart timeframes
    rf"|\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTHS}(?:,?\s+\d{{4}})?\b"  # 17 December 2026
    rf"|\b{_MONTHS}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?\b"  # December 17, 2026
    rf"|\b{_MONTHS}\s+\d{{4}}\b"
    r"|\b(?:in|since|during|of|from|to|until|by|year)\s+(?:19|20)\d{2}\b(?![.,]?\d)"  # in 2025
    r"|^\s*\d{1,2}[.)]\s",  # numbered lists
    re.I | re.M,
)
_NUMBER = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?:\s?(?:k|thousand|mn|million|bn|billion)\b)?", re.I)
_SCALE = {"k": 3, "thousand": 3, "mn": 6, "million": 6, "bn": 9, "billion": 9}
_ROUGHLY = re.compile(
    r"(?:about|around|roughly|approximately|nearly|almost|over|under|near|close to|~|≈)\s*[$€£]?$", re.I
)
_REFERENCE = re.compile(r"\bE\d+\b")
SMALL = 10  # counts such as "three reasons" or "2 bars" are not market data


@dataclass(frozen=True)
class Check:
    numbers: int
    unverified: list[str]
    bad_references: list[str]

    @property
    def ok(self) -> bool:
        return not self.unverified and not self.bad_references


def numbers_in(text: str) -> set[Decimal]:
    """Every number in the evidence, ignoring sign: "down 3.2%" matches -3.2. Dates and times
    are left out, or their digits would vouch for unrelated figures."""
    out = set()
    for m in re.finditer(r"\d+(?:,\d{3})*(?:\.\d+)?", _IGNORE.sub(" ", text.translate(_ARABIC))):
        try:
            out.add(Decimal(m.group().replace(",", "")))
        except InvalidOperation:  # pragma: no cover - the pattern only matches numbers
            continue
    return out


def check_answer(answer: str, evidence: str, question: str, evidence_ids: set[str]) -> Check:
    text = answer.translate(_ARABIC)
    cleaned = _IGNORE.sub(lambda m: " " * len(m.group()), text)
    known = numbers_in(evidence) | numbers_in(question)
    count = 0
    unverified: list[str] = []
    for m in _NUMBER.finditer(cleaned):
        shown = m.group().strip()
        digits = re.match(r"[\d,.]+", shown).group()  # type: ignore[union-attr]
        value = Decimal(digits.replace(",", ""))
        unit = shown[len(digits) :].strip().lower()
        percent = cleaned[m.end() : m.end() + 2].lstrip().startswith("%")
        if not unit and not percent and value < SMALL and value == value.to_integral():
            continue
        count += 1
        step = Decimal(1).scaleb(value.as_tuple().exponent + _SCALE.get(unit, 0))  # type: ignore[operator]
        if _ROUGHLY.search(cleaned[: m.start()]) and not unit and value == value.to_integral() and value:
            # "about 45,800": the zeros at the end are rounding
            step = Decimal(10) ** (len(str(int(value))) - len(str(int(value)).rstrip("0")))
        value = value.scaleb(_SCALE.get(unit, 0))
        if not any(abs(value - k) * 2 <= step for k in known) and shown not in unverified:
            unverified.append(shown)
    bad = sorted({r for r in _REFERENCE.findall(" ".join(re.findall(r"\[[^\]]*\]", text))) if r not in evidence_ids})
    return Check(count, unverified, bad)
