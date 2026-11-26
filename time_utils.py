"""UTC storage helpers.

SQLite returns offset-naive datetimes. PostgreSQL timestamptz values come back
offset-aware. Arithmetic must go through ``ensure_utc`` so those two shapes
can be subtracted. Naive values read from the database are UTC clocks with the
zone stripped, not London wall time.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
LONDON = ZoneInfo("Europe/London")


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_utc(dt: datetime) -> datetime:
    """Return a UTC-aware datetime safe to subtract from other instants.

    Offset-naive values are labelled UTC. They are not converted, because the
    database stores the UTC clock and SQLite drops the offset on read.
    Offset-aware values are converted to UTC.
    """
    if dt.tzinfo is None or dt.utcoffset() is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_local_to_utc(dt: datetime) -> datetime:
    """Interpret a client datetime and return UTC.

    A value without an offset is Europe/London wall time. A value that already
    carries an offset is converted to UTC.
    """
    if dt.tzinfo is None or dt.utcoffset() is None:
        return dt.replace(tzinfo=LONDON).astimezone(UTC)
    return dt.astimezone(UTC)


def month_range_in_utc(year: int, month: int) -> tuple[datetime, datetime]:
    """London calendar month as a half-open UTC interval ``[start, end)``."""
    if month < 1 or month > 12:
        raise ValueError("month must be between 1 and 12")
    if year < 1 or year > 9999:
        raise ValueError("year is out of range")
    start_local = datetime(year, month, 1, tzinfo=LONDON)
    if month == 12:
        if year == 9999:
            raise ValueError("year is out of range")
        end_local = datetime(year + 1, 1, 1, tzinfo=LONDON)
    else:
        end_local = datetime(year, month + 1, 1, tzinfo=LONDON)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)
