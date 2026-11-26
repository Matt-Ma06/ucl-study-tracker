"""Check-in state machine and study-session history."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import selectinload
from sqlmodel import Session, select

from database import get_session
from location_service import clean_desk_number, clean_note, create_location_record
from models import (
    CheckInRequest,
    CheckInResponse,
    CheckoutRequest,
    Location,
    LocationRead,
    ManualSessionCreate,
    PauseLog,
    PauseLogRead,
    RecentSpotRead,
    SessionRead,
    SessionStatus,
    SessionTransitionRead,
    SessionUpdate,
    StudySession,
    UnclosedSessionRead,
)
from time_utils import ensure_utc, month_range_in_utc, parse_local_to_utc, utc_now

router = APIRouter()


def recalculate_net_seconds(session: StudySession, pause_logs: list[PauseLog]) -> int:
    """Set net study time and mark the session completed.

    Closed pauses are clipped to ``[start_time, end_time]`` so a pause that
    hangs over either edge cannot produce a negative duration.
    """
    if session.end_time is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A completed session needs an end_time",
        )
    start = ensure_utc(session.start_time)
    end = ensure_utc(session.end_time)
    if end < start:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_time cannot be earlier than start_time",
        )
    gross = int((end - start).total_seconds())
    paused = 0
    for log in pause_logs:
        if log.pause_end is None:
            continue
        paused += _overlap_seconds(
            ensure_utc(log.pause_start),
            ensure_utc(log.pause_end),
            start,
            end,
        )
    net = max(0, gross - paused)
    session.net_seconds = net
    session.status = SessionStatus.COMPLETED
    return net


def _overlap_seconds(
    pause_start: datetime,
    pause_end: datetime,
    window_start: datetime,
    window_end: datetime,
) -> int:
    clip_start = max(pause_start, window_start)
    clip_end = min(pause_end, window_end)
    if clip_end <= clip_start:
        return 0
    return int((clip_end - clip_start).total_seconds())


def _get_study_session(db: Session, session_id: int) -> StudySession:
    study = db.get(StudySession, session_id)
    if study is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return study


def _load_pause_logs(db: Session, session_id: int) -> list[PauseLog]:
    return list(
        db.exec(
            select(PauseLog)
            .where(PauseLog.session_id == session_id)
            .order_by(PauseLog.pause_start)
        ).all()
    )


def _open_pause_logs(logs: list[PauseLog]) -> list[PauseLog]:
    return [log for log in logs if log.pause_end is None]


def _pause_duration_seconds(log: PauseLog) -> int | None:
    if log.pause_end is None:
        return None
    return max(0, int((ensure_utc(log.pause_end) - ensure_utc(log.pause_start)).total_seconds()))


def _location_read(location: Location | None) -> LocationRead | None:
    if location is None:
        return None
    return LocationRead(
        id=location.id,  # type: ignore[arg-type]
        name=location.name,
        room=location.room,
        postcode=location.postcode,
        lat=location.lat,
        lng=location.lng,
        is_custom=location.is_custom,
    )


def _to_session_read(
    study: StudySession,
    logs: list[PauseLog],
    *,
    last_pause_seconds: int | None = None,
) -> dict:
    payload = {
        "id": study.id,
        "location_id": study.location_id,
        "desk_number": study.desk_number,
        "start_time": ensure_utc(study.start_time),
        "end_time": ensure_utc(study.end_time) if study.end_time is not None else None,
        "status": study.status,
        "net_seconds": study.net_seconds,
        "is_manual": study.is_manual,
        "note": study.note,
        "location": _location_read(study.location),
        "pause_logs": [
            PauseLogRead(
                id=log.id,  # type: ignore[arg-type]
                pause_start=ensure_utc(log.pause_start),
                pause_end=ensure_utc(log.pause_end) if log.pause_end is not None else None,
                pause_seconds=_pause_duration_seconds(log),
            )
            for log in logs
        ],
    }
    if last_pause_seconds is not None:
        payload["last_pause_seconds"] = last_pause_seconds
    return payload


def _centered_pause(
    session_id: int,
    start: datetime,
    end: datetime,
    pause_minutes: int,
) -> PauseLog | None:
    if pause_minutes == 0:
        return None
    if pause_minutes < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="pause_minutes cannot be negative",
        )
    span = end - start
    if span <= timedelta(0):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_time must be later than start_time",
        )
    pause_delta = timedelta(minutes=pause_minutes)
    if pause_delta > span:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="pause_minutes exceeds the session duration",
        )
    midpoint = start + span / 2
    half = pause_delta / 2
    return PauseLog(
        session_id=session_id,
        pause_start=midpoint - half,
        pause_end=midpoint + half,
    )


def _replace_pauses(db: Session, study: StudySession, pause_minutes: int) -> list[PauseLog]:
    if study.end_time is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="pause_minutes requires an end_time",
        )
    start = ensure_utc(study.start_time)
    end = ensure_utc(study.end_time)
    if end < start:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_time cannot be earlier than start_time",
        )
    for log in _load_pause_logs(db, study.id):  # type: ignore[arg-type]
        db.delete(log)
    db.flush()
    created = _centered_pause(study.id, start, end, pause_minutes)  # type: ignore[arg-type]
    if created is not None:
        db.add(created)
        db.flush()
    return _load_pause_logs(db, study.id)  # type: ignore[arg-type]


def _close_open_pauses(db: Session, study: StudySession, end_time: datetime) -> None:
    """Close a paused session's open pause, or drop it when it starts after checkout."""
    for log in _load_pause_logs(db, study.id):  # type: ignore[arg-type]
        if log.pause_end is not None:
            continue
        pause_start = ensure_utc(log.pause_start)
        if end_time < pause_start:
            db.delete(log)
        else:
            log.pause_end = max(pause_start, end_time)


def _finish(db: Session, study: StudySession) -> dict:
    db.commit()
    db.refresh(study)
    logs = _load_pause_logs(db, study.id)  # type: ignore[arg-type]
    return _to_session_read(study, logs)


@router.post("/checkin", response_model=CheckInResponse, status_code=status.HTTP_201_CREATED)
def check_in(body: CheckInRequest, db: Session = Depends(get_session)) -> CheckInResponse:
    unclosed_rows = list(
        db.exec(
            select(StudySession)
            .where(StudySession.status.in_([SessionStatus.ACTIVE, SessionStatus.PAUSED]))  # type: ignore[attr-defined]
            .options(selectinload(StudySession.location))  # type: ignore[arg-type]
            .order_by(StudySession.start_time.desc())  # type: ignore[attr-defined]
        ).all()
    )
    unclosed = [
        UnclosedSessionRead(
            id=row.id,  # type: ignore[arg-type]
            location_name=row.location.name if row.location is not None else "",
            room=row.location.room if row.location is not None else "",
            desk_number=row.desk_number,
            start_time=ensure_utc(row.start_time),
            status=row.status,
        )
        for row in unclosed_rows
    ]
    location = create_location_record(
        db,
        location_id=body.location_id,
        name=body.name,
        room=body.room,
        postcode=body.postcode,
        reject_duplicate=False,
    )
    study = StudySession(
        location_id=location.id,  # type: ignore[arg-type]
        desk_number=clean_desk_number(body.desk_number),
        start_time=utc_now(),
        status=SessionStatus.ACTIVE,
        net_seconds=0,
        is_manual=False,
        note=clean_note(body.note),
    )
    db.add(study)
    db.commit()
    db.refresh(study)
    return CheckInResponse(
        session=SessionRead(**_to_session_read(study, [])),
        unclosed_sessions=unclosed,
    )


@router.post("/sessions/{session_id}/pause", response_model=SessionRead)
def pause_session(session_id: int, db: Session = Depends(get_session)) -> dict:
    study = _get_study_session(db, session_id)
    if study.status != SessionStatus.ACTIVE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only an active session can be paused",
        )
    study.status = SessionStatus.PAUSED
    db.add(PauseLog(session_id=study.id, pause_start=utc_now()))  # type: ignore[arg-type]
    return _finish(db, study)


@router.post("/sessions/{session_id}/resume", response_model=SessionTransitionRead)
def resume_session(session_id: int, db: Session = Depends(get_session)) -> dict:
    study = _get_study_session(db, session_id)
    if study.status != SessionStatus.PAUSED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only a paused session can be resumed",
        )
    open_logs = _open_pause_logs(_load_pause_logs(db, study.id))  # type: ignore[arg-type]
    if not open_logs:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Paused session has no open pause",
        )
    now = utc_now()
    latest = max(open_logs, key=lambda log: ensure_utc(log.pause_start))
    for log in open_logs:
        log.pause_end = now
    study.status = SessionStatus.ACTIVE
    db.commit()
    db.refresh(study)
    logs = _load_pause_logs(db, study.id)  # type: ignore[arg-type]
    closed = next(log for log in logs if log.id == latest.id)
    return _to_session_read(study, logs, last_pause_seconds=_pause_duration_seconds(closed))


@router.post("/sessions/{session_id}/checkout", response_model=SessionRead)
def checkout_session(
    session_id: int,
    body: CheckoutRequest | None = Body(default=None),
    db: Session = Depends(get_session),
) -> dict:
    study = _get_study_session(db, session_id)
    if study.status == SessionStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Session is already completed",
        )
    end_time = utc_now() if body is None or body.end_time is None else parse_local_to_utc(body.end_time)
    start = ensure_utc(study.start_time)
    if end_time < start:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_time cannot be earlier than start_time",
        )
    if study.status == SessionStatus.PAUSED:
        _close_open_pauses(db, study, end_time)
    study.end_time = end_time
    db.flush()
    recalculate_net_seconds(study, _load_pause_logs(db, study.id))  # type: ignore[arg-type]
    return _finish(db, study)


@router.post("/sessions/manual", response_model=SessionRead, status_code=status.HTTP_201_CREATED)
def create_manual_session(
    body: ManualSessionCreate,
    db: Session = Depends(get_session),
) -> dict:
    start = parse_local_to_utc(body.start_time)
    end = parse_local_to_utc(body.end_time)
    if end <= start:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_time must be later than start_time",
        )
    location = create_location_record(
        db,
        location_id=body.location_id,
        name=body.name,
        room=body.room,
        postcode=body.postcode,
        reject_duplicate=False,
    )
    study = StudySession(
        location_id=location.id,  # type: ignore[arg-type]
        desk_number=clean_desk_number(body.desk_number),
        start_time=start,
        end_time=end,
        status=SessionStatus.COMPLETED,
        net_seconds=0,
        is_manual=True,
        note=clean_note(body.note),
    )
    db.add(study)
    db.flush()
    pause = _centered_pause(study.id, start, end, body.pause_minutes)  # type: ignore[arg-type]
    if pause is not None:
        db.add(pause)
        db.flush()
    recalculate_net_seconds(study, _load_pause_logs(db, study.id))  # type: ignore[arg-type]
    return _finish(db, study)


@router.get("/sessions/recent-spots", response_model=list[RecentSpotRead])
def recent_spots(db: Session = Depends(get_session)) -> list[RecentSpotRead]:
    rows = db.exec(
        select(StudySession)
        .options(selectinload(StudySession.location))  # type: ignore[arg-type]
        .order_by(StudySession.start_time.desc())  # type: ignore[attr-defined]
    ).all()
    seen: set[tuple[int, str | None]] = set()
    spots: list[RecentSpotRead] = []
    for row in rows:
        if row.location is None:
            continue
        key = (row.location_id, row.desk_number)
        if key in seen:
            continue
        seen.add(key)
        spots.append(
            RecentSpotRead(
                location_id=row.location_id,
                desk_number=row.desk_number,
                location_name=row.location.name,
                room=row.location.room,
            )
        )
        if len(spots) == 5:
            break
    return spots


@router.get("/sessions", response_model=list[SessionRead])
def list_sessions(
    year: int | None = Query(default=None),
    month: int | None = Query(default=None),
    session_status: SessionStatus | None = Query(default=None, alias="status"),
    db: Session = Depends(get_session),
) -> list[dict]:
    if (year is None) != (month is None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="year and month must be provided together",
        )
    statement = select(StudySession).options(
        selectinload(StudySession.location),  # type: ignore[arg-type]
        selectinload(StudySession.pause_logs),  # type: ignore[arg-type]
    )
    if year is not None and month is not None:
        try:
            start, end = month_range_in_utc(year, month)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        statement = statement.where(StudySession.start_time >= start, StudySession.start_time < end)
    if session_status is not None:
        statement = statement.where(StudySession.status == session_status)
    statement = statement.order_by(StudySession.start_time.desc())  # type: ignore[attr-defined]
    rows = list(db.exec(statement).all())
    payloads = []
    for row in rows:
        logs = sorted(row.pause_logs, key=lambda log: ensure_utc(log.pause_start))
        payloads.append(_to_session_read(row, logs))
    return payloads


@router.put("/sessions/{session_id}", response_model=SessionRead)
def update_session(
    session_id: int,
    body: SessionUpdate,
    db: Session = Depends(get_session),
) -> dict:
    study = _get_study_session(db, session_id)
    fields = body.model_fields_set

    if "location_id" in fields:
        if body.location_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="location_id cannot be null",
            )
        location = db.get(Location, body.location_id)
        if location is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Location not found")
        study.location_id = body.location_id

    if "desk_number" in fields:
        study.desk_number = clean_desk_number(body.desk_number)
    if "note" in fields:
        study.note = clean_note(body.note)
    if "start_time" in fields:
        if body.start_time is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="start_time cannot be null",
            )
        study.start_time = parse_local_to_utc(body.start_time)
    if "end_time" in fields:
        if body.end_time is None:
            if study.status == SessionStatus.COMPLETED:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="A completed session needs an end_time",
                )
            study.end_time = None
        else:
            study.end_time = parse_local_to_utc(body.end_time)

    if study.end_time is not None and ensure_utc(study.end_time) < ensure_utc(study.start_time):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_time cannot be earlier than start_time",
        )

    if body.pause_minutes is not None:
        logs = _replace_pauses(db, study, body.pause_minutes)
    elif body.clear_pauses:
        for log in _load_pause_logs(db, study.id):  # type: ignore[arg-type]
            db.delete(log)
        db.flush()
        logs = []
    elif body.delete_pause_id is not None:
        target = db.get(PauseLog, body.delete_pause_id)
        if target is None or target.session_id != study.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pause log not found")
        db.delete(target)
        db.flush()
        logs = _load_pause_logs(db, study.id)  # type: ignore[arg-type]
    else:
        logs = _load_pause_logs(db, study.id)  # type: ignore[arg-type]

    if study.status == SessionStatus.PAUSED and not _open_pause_logs(logs):
        study.status = SessionStatus.ACTIVE

    if study.status == SessionStatus.COMPLETED:
        recalculate_net_seconds(study, logs)
    return _finish(db, study)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(session_id: int, db: Session = Depends(get_session)) -> None:
    study = _get_study_session(db, session_id)
    for log in _load_pause_logs(db, study.id):  # type: ignore[arg-type]
        db.delete(log)
    db.delete(study)
    db.commit()

