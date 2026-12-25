"""Reading post dates, together with how exact each date is.

Google often shows only "3 weeks ago". Storing that as a precise moment would
invent a weekday and shift the date on every run, so the precision is kept.
"""
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import dateparser

PRECISION_ORDER = ("exact", "hour", "day", "week", "month", "year")
_UNITS = {
    "second": (timedelta(seconds=1), "hour"),
    "minute": (timedelta(minutes=1), "hour"),
    "hour": (timedelta(hours=1), "hour"),
    "day": (timedelta(days=1), "day"),
    "week": (timedelta(weeks=1), "week"),
    "month": (timedelta(days=30.44), "month"),
    "year": (timedelta(days=365.25), "year"),
}
_RELATIVE = re.compile(r"^(?:edited |posted |updated )?(a|an|\d+) (second|minute|hour|day|week|month|year)s? ago$", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_ABSOLUTE = re.compile(
    rf"^(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*,? )?"
    rf"(?:{_MONTH} (\d{{1,2}})(?:,? \d{{4}})?|(\d{{1,2}}) {_MONTH}(?:,? \d{{4}})?|{_MONTH} \d{{4}})$",
    re.I,
)
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_post_date(text: Optional[str], now: Optional[datetime] = None) -> Optional[tuple[datetime, str]]:
    """Return (UTC datetime, precision), or None when the text is not clearly a date."""
    text = " ".join((text or "").split())
    if not text or len(text) > 40:
        return None
    now = now or datetime.now(timezone.utc)

    lowered = text.lower()
    if lowered in {"just now", "now"}:
        return now, "hour"
    if lowered in {"today", "yesterday"}:
        return now - timedelta(days=lowered == "yesterday"), "day"

    match = _RELATIVE.match(text)
    if match:
        amount = 1 if match.group(1).lower() in {"a", "an"} else int(match.group(1))
        unit, precision = _UNITS[match.group(2).lower()]
        try:
            return now - unit * amount, precision
        except OverflowError:
            return None

    match = _ABSOLUTE.match(text)
    if not match and not _ISO.match(text):
        return None
    parsed = dateparser.parse(
        text,
        languages=["en"],
        settings={
            "PREFER_DATES_FROM": "past",
            "PREFER_DAY_OF_MONTH": "first",
            "RELATIVE_BASE": now.replace(tzinfo=None),
            "TIMEZONE": "UTC",
            "RETURN_AS_TIMEZONE_AWARE": True,
        },
    )
    if not parsed or parsed.year < 2005 or parsed > now + timedelta(days=1):
        return None
    has_day = not match or match.group(1) or match.group(2)
    return parsed, "day" if has_day else "month"


def is_more_precise(new: Optional[str], old: Optional[str]) -> bool:
    def rank(value: Optional[str]) -> int:
        return PRECISION_ORDER.index(value) if value in PRECISION_ORDER else len(PRECISION_ORDER)

    return rank(new) < rank(old)
