"""Time handling. "Now" comes from meta.json, never the system clock; everything is compared in IST.

IST is a fixed +05:30 offset (India has no daylight saving), so we avoid depending on a tz database,
which is missing on some Windows installs.
"""

import re
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")
SUPPORTED_TIMEZONE = "Asia/Kolkata"

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DAY_FIRST_DATE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")


def load_now(meta: dict) -> datetime:
    """Read the fixed "now" from meta.json and return it as an aware IST datetime."""
    if meta.get("timezone") != SUPPORTED_TIMEZONE:
        raise ValueError(f"Unsupported timezone in meta.json: {meta.get('timezone')!r}")
    now = parse_datetime(meta["now"])
    if now.tzinfo is None:
        raise ValueError("meta.json 'now' must include a UTC offset")
    return to_ist(now)


def parse_datetime(text: str) -> datetime:
    """Parse an ISO 8601 datetime ('Z' allowed). The result may be naive; callers decide what that means."""
    return datetime.fromisoformat(text.strip())


def to_ist(moment: datetime) -> datetime:
    return moment.astimezone(IST)


def format_datetime(moment: datetime) -> str:
    """Output format used everywhere, e.g. 2026-12-22T18:00:00+05:30 (matches sample_calls.json)."""
    return to_ist(moment).isoformat()


def parse_iso_date(text: str) -> date:
    """Strict YYYY-MM-DD, used for tool arguments. Anything else raises ValueError."""
    text = text.strip()
    if not _ISO_DATE.match(text):
        raise ValueError(f"Expected a date as YYYY-MM-DD, got {text!r}")
    return date.fromisoformat(text)


def parse_data_date(text: str) -> date:
    """Lenient parser for dates already in the dataset: YYYY-MM-DD or day-first DD/MM/YYYY.

    Day-first because one entry ('17/12/2026') can only be day-first, and that is the Indian convention.
    """
    text = text.strip()
    match = _DAY_FIRST_DATE.match(text)
    if match:
        day, month, year = (int(part) for part in match.groups())
        return date(year, month, day)
    return parse_iso_date(text)
