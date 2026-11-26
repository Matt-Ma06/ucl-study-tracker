"""Monthly study statistics.

Totals use the same London-month UTC window as ``GET /api/sessions``. Only
``COMPLETED`` sessions whose ``start_time`` falls in that window are counted,
so the summed ``net_seconds`` matches that ledger (open sessions stay at 0).
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import selectinload
from sqlmodel import Session, select

from database import get_session
from models import Location, SessionStatus, StudySession
from time_utils import LONDON, ensure_utc, month_range_in_utc

router = APIRouter(tags=["stats"])

SLOT_LABELS = ("08:00-12:00", "12:00-18:00", "18:00-22:00", "22:00-08:00")
SLOT_KEYS = {
    "08:00-12:00": "08-12",
    "12:00-18:00": "12-18",
    "18:00-22:00": "18-22",
    "22:00-08:00": "22-08",
}


def _hours(total_seconds: int) -> float:
    return round(total_seconds / 3600, 2)


def _previous_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _coerce_utc(value: datetime | str) -> datetime:
    """Normalise a timestamp from Python or from SQLite's ``min()`` text."""
    if isinstance(value, datetime):
        return ensure_utc(value)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    head, sep, tail = text.partition("T")
    if not sep and " " in text:
        head, _, tail = text.partition(" ")
        text = f"{head}T{tail}"
    return ensure_utc(datetime.fromisoformat(text))


def _overlap_seconds(
    left_start: datetime,
    left_end: datetime,
    right_start: datetime,
    right_end: datetime,
) -> int:
    """Absolute overlap in seconds.

    Same-tzinfo datetimes subtract wall time and skip a DST change, so both
    sides are converted to UTC before the comparison.
    """
    left_start = ensure_utc(left_start)
    left_end = ensure_utc(left_end)
    right_start = ensure_utc(right_start)
    right_end = ensure_utc(right_end)
    start = max(left_start, right_start)
    end = min(left_end, right_end)
    if end <= start:
        return 0
    return int((end - start).total_seconds())


def _study_intervals(
    start: datetime,
    end: datetime,
    pauses: list[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Subtract closed pauses from ``[start, end]`` and return study pieces."""
    clipped: list[tuple[datetime, datetime]] = []
    for pause_start, pause_end in pauses:
        piece_start = max(ensure_utc(pause_start), start)
        piece_end = min(ensure_utc(pause_end), end)
        if piece_end > piece_start:
            clipped.append((piece_start, piece_end))
    clipped.sort(key=lambda item: item[0])

    intervals: list[tuple[datetime, datetime]] = []
    cursor = start
    for pause_start, pause_end in clipped:
        if pause_start > cursor:
            intervals.append((cursor, pause_start))
        cursor = max(cursor, pause_end)
    if cursor < end:
        intervals.append((cursor, end))
    return intervals


def _london_clock(day: datetime, hour: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=LONDON)


def accumulate_slot_seconds(
    start: datetime,
    end: datetime,
    pauses: list[tuple[datetime, datetime]] | None = None,
) -> dict[str, int]:
    """Minutes-of-day intersection, split on Europe/London midnights.

    The overnight bucket is ``00:00-08:00`` plus ``22:00-24:00`` on each
    London calendar day, which together are ``22:00-08:00``.
    """
    totals = {label: 0 for label in SLOT_LABELS}
    start_utc = ensure_utc(start)
    end_utc = ensure_utc(end)
    if end_utc <= start_utc:
        return totals

    for piece_start, piece_end in _study_intervals(start_utc, end_utc, list(pauses or [])):
        local_start = piece_start.astimezone(LONDON)
        local_end = piece_end.astimezone(LONDON)
        cursor = local_start
        while cursor < local_end:
            next_midnight = datetime(cursor.year, cursor.month, cursor.day, tzinfo=LONDON) + timedelta(days=1)
            day_end = min(local_end, next_midnight)
            windows = {
                "08:00-12:00": [(_london_clock(cursor, 8), _london_clock(cursor, 12))],
                "12:00-18:00": [(_london_clock(cursor, 12), _london_clock(cursor, 18))],
                "18:00-22:00": [(_london_clock(cursor, 18), _london_clock(cursor, 22))],
                "22:00-08:00": [(_london_clock(cursor, 0), _london_clock(cursor, 8)), (_london_clock(cursor, 22), next_midnight)],
            }
            for label, ranges in windows.items():
                for window_start, window_end in ranges:
                    totals[label] += _overlap_seconds(cursor, day_end, window_start, window_end)
            cursor = day_end
    return totals


def _completed_sessions(db: Session, year: int, month: int) -> list[StudySession]:
    start, end = month_range_in_utc(year, month)
    statement = (
        select(StudySession)
        .where(
            StudySession.status == SessionStatus.COMPLETED,
            StudySession.start_time >= start,
            StudySession.start_time < end,
        )
        .options(
            selectinload(StudySession.location),  # type: ignore[arg-type]
            selectinload(StudySession.pause_logs),  # type: ignore[arg-type]
        )
    )
    return list(db.exec(statement).all())


def _time_slots(sessions: list[StudySession]) -> list[dict]:
    totals = {label: 0 for label in SLOT_LABELS}
    for study in sessions:
        if study.end_time is None:
            continue
        pauses = [
            (log.pause_start, log.pause_end)
            for log in study.pause_logs
            if log.pause_end is not None
        ]
        for label, seconds in accumulate_slot_seconds(study.start_time, study.end_time, pauses).items():
            totals[label] += seconds
    total_seconds = sum(totals.values())
    minutes = {label: round(seconds / 60, 1) for label, seconds in totals.items()}
    if total_seconds <= 0:
        percents = {label: 0.0 for label in SLOT_LABELS}
    else:
        percents = {
            label: round(totals[label] / total_seconds * 100, 1)
            for label in SLOT_LABELS
        }
        drift = round(100 - sum(percents.values()), 1)
        if drift:
            largest = max(SLOT_LABELS, key=lambda label: totals[label])
            percents[largest] = round(percents[largest] + drift, 1)
    return [
        {
            "key": SLOT_KEYS[label],
            "label": label,
            "minutes": minutes[label],
            "percent": percents[label],
        }
        for label in SLOT_LABELS
    ]


def _new_rooms(db: Session, year: int, month: int) -> list[dict]:
    start, end = month_range_in_utc(year, month)
    grouped = db.exec(
        select(StudySession.location_id, func.min(StudySession.start_time))
        .where(StudySession.status == SessionStatus.COMPLETED)
        .group_by(StudySession.location_id)
    ).all()
    first_by_location: dict[int, datetime] = {}
    for location_id, first_time in grouped:
        if location_id is None or first_time is None:
            continue
        first = _coerce_utc(first_time)
        if start <= first < end:
            first_by_location[int(location_id)] = first
    if not first_by_location:
        return []
    locations = db.exec(select(Location).where(Location.id.in_(list(first_by_location)))).all()  # type: ignore[attr-defined]
    found = {location.id: location for location in locations}
    rooms = []
    for location_id, first in first_by_location.items():
        location = found.get(location_id)
        if location is None:
            continue
        rooms.append(
            {
                "location_id": location_id,
                "name": location.name,
                "room": location.room,
                "first_visit_time": first,
            }
        )
    rooms.sort(key=lambda item: (item["first_visit_time"], item["name"].lower(), item["room"].lower()))
    return rooms


def build_monthly_stats(db: Session, year: int, month: int) -> dict:
    current = _completed_sessions(db, year, month)
    previous_year, previous_month = _previous_month(year, month)
    previous = _completed_sessions(db, previous_year, previous_month)

    total_seconds = sum(study.net_seconds for study in current)
    previous_seconds = sum(study.net_seconds for study in previous)
    minutes = [study.net_seconds / 60 for study in current]
    if minutes:
        mean_minutes = round(float(statistics.mean(minutes)), 2)
        median_minutes = round(float(statistics.median(minutes)), 2)
    else:
        mean_minutes = 0
        median_minutes = 0
    if previous_seconds == 0:
        percent_change = None
    else:
        percent_change = round((total_seconds - previous_seconds) / previous_seconds * 100, 1)

    libraries: dict[str, dict] = {}
    room_desks: dict[tuple[str, str, str | None], dict] = {}
    bubbles: dict[str, dict] = {}

    for study in current:
        location = study.location
        if location is None:
            continue
        seconds = study.net_seconds
        library = libraries.setdefault(
            location.name,
            {"name": location.name, "total_seconds": 0, "session_count": 0},
        )
        library["total_seconds"] += seconds
        library["session_count"] += 1

        desk_key = (location.name, location.room, study.desk_number)
        desk = room_desks.setdefault(
            desk_key,
            {
                "name": location.name,
                "room": location.room,
                "desk_number": study.desk_number,
                "total_seconds": 0,
                "session_count": 0,
            },
        )
        desk["total_seconds"] += seconds
        desk["session_count"] += 1

        bubble = bubbles.setdefault(
            location.name,
            {
                "name": location.name,
                "postcode": location.postcode,
                "lat": location.lat,
                "lng": location.lng,
                "anchor_id": location.id or 0,
                "total_seconds": 0,
                "session_count": 0,
                "rooms": {},
            },
        )
        if location.id is not None and location.id < bubble["anchor_id"]:
            bubble["anchor_id"] = location.id
            bubble["postcode"] = location.postcode
            bubble["lat"] = location.lat
            bubble["lng"] = location.lng
        bubble["total_seconds"] += seconds
        bubble["session_count"] += 1
        room = bubble["rooms"].setdefault(
            location.room,
            {"room": location.room, "total_seconds": 0, "session_count": 0, "desks": {}},
        )
        room["total_seconds"] += seconds
        room["session_count"] += 1
        desk_row = room["desks"].setdefault(
            study.desk_number,
            {"desk_number": study.desk_number, "total_seconds": 0, "session_count": 0},
        )
        desk_row["total_seconds"] += seconds
        desk_row["session_count"] += 1

    def with_hours(row: dict) -> dict:
        payload = dict(row)
        payload["total_hours"] = _hours(payload["total_seconds"])
        return payload

    by_library = [with_hours(row) for row in libraries.values()]
    by_library.sort(key=lambda row: (-row["total_seconds"], row["name"].lower()))
    by_room_desk = [with_hours(row) for row in room_desks.values()]
    by_room_desk.sort(
        key=lambda row: (
            -row["total_seconds"],
            row["name"].lower(),
            row["room"].lower(),
            row["desk_number"] or "",
        )
    )

    map_bubbles = []
    for bubble in bubbles.values():
        rooms = []
        for room in bubble["rooms"].values():
            desks = [with_hours(desk) for desk in room["desks"].values()]
            desks.sort(key=lambda row: (-row["total_seconds"], row["desk_number"] or ""))
            rooms.append(
                {
                    "room": room["room"],
                    "total_seconds": room["total_seconds"],
                    "total_hours": _hours(room["total_seconds"]),
                    "session_count": room["session_count"],
                    "desks": desks,
                }
            )
        rooms.sort(key=lambda row: (-row["total_seconds"], row["room"].lower()))
        map_bubbles.append(
            {
                "name": bubble["name"],
                "postcode": bubble["postcode"],
                "lat": bubble["lat"],
                "lng": bubble["lng"],
                "total_seconds": bubble["total_seconds"],
                "total_hours": _hours(bubble["total_seconds"]),
                "session_count": bubble["session_count"],
                "rooms": rooms,
            }
        )
    map_bubbles.sort(key=lambda row: (-row["total_seconds"], row["name"].lower()))

    return {
        "year": year,
        "month": month,
        "summary": {
            "total_seconds": total_seconds,
            "total_hours": _hours(total_seconds),
            "session_count": len(current),
            "mean_minutes": mean_minutes,
            "median_minutes": median_minutes,
        },
        "mom_comparison": {
            "diff_hours": _hours(total_seconds - previous_seconds),
            "percent_change": percent_change,
        },
        "rankings": {
            "by_library": by_library,
            "by_room_desk": by_room_desk,
        },
        "time_slots": _time_slots(current),
        "new_rooms": _new_rooms(db, year, month),
        "map_bubbles": map_bubbles,
    }


@router.get("/stats/monthly")
def monthly_stats(
    year: int | None = Query(default=None),
    month: int | None = Query(default=None),
    db: Session = Depends(get_session),
) -> dict:
    london_now = datetime.now(LONDON)
    resolved_year = london_now.year if year is None else year
    resolved_month = london_now.month if month is None else month
    try:
        month_range_in_utc(resolved_year, resolved_month)
        previous_year, previous_month = _previous_month(resolved_year, resolved_month)
        month_range_in_utc(previous_year, previous_month)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return build_monthly_stats(db, resolved_year, resolved_month)
