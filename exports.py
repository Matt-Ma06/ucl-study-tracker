"""CSV ledger and JSON backup downloads.

Both routes live under the ``/api`` router, so they inherit ``verify_pin``.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import selectinload
from sqlmodel import Session, select

from database import get_session
from models import Location, PauseLog, SessionStatus, StudySession
from sessions import _overlap_seconds
from time_utils import LONDON, ensure_utc, utc_now

router = APIRouter(tags=["export"])

CSV_HEADERS = (
    "id",
    "伦敦日期",
    "图书馆名称",
    "自习室",
    "桌号",
    "开始时间（伦敦时间）",
    "结束时间（伦敦时间）",
    "净学习分钟数",
    "净学习小时数",
    "暂停总分钟数",
    "状态",
    "是否手动补卡",
    "备注",
)

STATUS_LABELS = {
    SessionStatus.ACTIVE: "进行中",
    SessionStatus.PAUSED: "已暂停",
    SessionStatus.COMPLETED: "已完成",
}

_FORMULA_PREFIXES = ("=", "+", "-", "@")


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return ensure_utc(value).isoformat()


def _london_stamp(value: datetime | None) -> str:
    if value is None:
        return ""
    return ensure_utc(value).astimezone(LONDON).strftime("%Y-%m-%d %H:%M:%S")


def _status_label(status: SessionStatus | str) -> str:
    if isinstance(status, SessionStatus):
        return STATUS_LABELS[status]
    try:
        return STATUS_LABELS[SessionStatus(str(status))]
    except ValueError:
        return str(status)


def _excel_text(value: object) -> str:
    """Keep a cell as text when Excel would treat a leading character as a formula."""
    text = "" if value is None else str(value)
    if not text:
        return ""
    safe_lines = [
        "'" + line if line.startswith(_FORMULA_PREFIXES) else line
        for line in text.splitlines()
    ]
    return "\n".join(safe_lines)


def _pause_seconds(study: StudySession, now: datetime) -> int:
    """Closed and still-open pauses, clipped to the session window."""
    start = ensure_utc(study.start_time)
    window_end = ensure_utc(study.end_time) if study.end_time is not None else now
    total = 0
    for log in study.pause_logs:
        pause_start = ensure_utc(log.pause_start)
        pause_end = ensure_utc(log.pause_end) if log.pause_end is not None else now
        total += _overlap_seconds(pause_start, pause_end, start, window_end)
    return total


def _net_seconds(study: StudySession, pause_seconds: int, now: datetime) -> int:
    """Completed rows use the stored total. Open rows are measured up to now."""
    if study.status == SessionStatus.COMPLETED:
        return study.net_seconds
    start = ensure_utc(study.start_time)
    window_end = ensure_utc(study.end_time) if study.end_time is not None else now
    gross = max(0, int((window_end - start).total_seconds()))
    return max(0, gross - pause_seconds)


def _minutes(total_seconds: int) -> float:
    return round(total_seconds / 60, 2)


def _hours(total_seconds: int) -> float:
    return round(total_seconds / 3600, 2)


def _load_sessions(db: Session) -> list[StudySession]:
    statement = (
        select(StudySession)
        .options(
            selectinload(StudySession.location),  # type: ignore[arg-type]
            selectinload(StudySession.pause_logs),  # type: ignore[arg-type]
        )
        .order_by(StudySession.start_time, StudySession.id)  # type: ignore[attr-defined]
    )
    return list(db.exec(statement).all())


def _csv_row(study: StudySession, now: datetime) -> list[object]:
    location = study.location
    paused = _pause_seconds(study, now)
    net = _net_seconds(study, paused, now)
    return [
        study.id,
        _excel_text(_london_stamp(study.start_time)[:10]),
        _excel_text(location.name if location is not None else ""),
        _excel_text(location.room if location is not None else ""),
        _excel_text(study.desk_number or ""),
        _excel_text(_london_stamp(study.start_time)),
        _excel_text(_london_stamp(study.end_time)),
        _minutes(net),
        _hours(net),
        _minutes(paused),
        _excel_text(_status_label(study.status)),
        "是" if study.is_manual else "否",
        _excel_text(study.note or ""),
    ]


def build_csv(db: Session) -> bytes:
    now = utc_now()
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_HEADERS)
    for study in _load_sessions(db):
        writer.writerow(_csv_row(study, now))
    return buffer.getvalue().encode("utf-8-sig")


def _location_row(location: Location) -> dict:
    return {
        "id": location.id,
        "name": location.name,
        "room": location.room,
        "postcode": location.postcode,
        "lat": location.lat,
        "lng": location.lng,
        "is_custom": location.is_custom,
    }


def _session_row(study: StudySession) -> dict:
    status = study.status.value if isinstance(study.status, SessionStatus) else str(study.status)
    return {
        "id": study.id,
        "location_id": study.location_id,
        "desk_number": study.desk_number,
        "start_time": _iso(study.start_time),
        "end_time": _iso(study.end_time),
        "status": status,
        "net_seconds": study.net_seconds,
        "is_manual": study.is_manual,
        "note": study.note,
    }


def _pause_row(log: PauseLog) -> dict:
    return {
        "id": log.id,
        "session_id": log.session_id,
        "pause_start": _iso(log.pause_start),
        "pause_end": _iso(log.pause_end),
    }


def build_backup(db: Session) -> dict:
    locations = list(db.exec(select(Location).order_by(Location.id)).all())  # type: ignore[attr-defined]
    sessions = list(db.exec(select(StudySession).order_by(StudySession.id)).all())  # type: ignore[attr-defined]
    pauses = list(db.exec(select(PauseLog).order_by(PauseLog.id)).all())  # type: ignore[attr-defined]
    return {
        "exported_at": utc_now().isoformat(),
        "locations": [_location_row(location) for location in locations],
        "study_sessions": [_session_row(study) for study in sessions],
        "pause_logs": [_pause_row(log) for log in pauses],
    }


def _attachment(filename: str) -> dict[str, str]:
    return {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    }


@router.get("/export/csv")
def export_csv(db: Session = Depends(get_session)) -> Response:
    return Response(
        content=build_csv(db),
        media_type="text/csv; charset=utf-8",
        headers=_attachment("study-sessions.csv"),
    )


@router.get("/export/json")
def export_json(db: Session = Depends(get_session)) -> Response:
    body = json.dumps(build_backup(db), ensure_ascii=False, indent=2).encode("utf-8")
    return Response(
        content=body,
        media_type="application/json; charset=utf-8",
        headers=_attachment("study-backup.json"),
    )
