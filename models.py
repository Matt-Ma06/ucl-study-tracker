"""Study tracker tables shared by SQLite and PostgreSQL."""

from datetime import datetime
from enum import Enum

from sqlalchemy import Column, DateTime, Enum as SAEnum, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel


class SessionStatus(str, Enum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"


def _enum_values(enum_cls: type[Enum]) -> list[str]:
    return [member.value for member in enum_cls]


class Location(SQLModel, table=True):
    __tablename__ = "location"
    __table_args__ = (
        UniqueConstraint("name", "room", name="uq_location_name_room"),
    )

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, max_length=120)
    room: str = Field(default="General Area", max_length=120)
    postcode: str = Field(max_length=16)
    lat: float
    lng: float
    is_custom: bool = Field(default=False)

    sessions: list["StudySession"] = Relationship(back_populates="location")


class StudySession(SQLModel, table=True):
    __tablename__ = "study_session"

    id: int | None = Field(default=None, primary_key=True)
    location_id: int = Field(foreign_key="location.id", index=True)
    desk_number: str | None = Field(default=None, max_length=32)
    # timezone=True is TIMESTAMPTZ on PostgreSQL (offset-aware). SQLite still
    # stores a naive UTC clock and returns offset-naive datetimes.
    start_time: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    end_time: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    status: SessionStatus = Field(
        default=SessionStatus.ACTIVE,
        sa_column=Column(
            SAEnum(
                SessionStatus,
                name="session_status",
                native_enum=False,
                length=16,
                values_callable=_enum_values,
            ),
            nullable=False,
        ),
    )
    net_seconds: int = Field(default=0, ge=0)
    is_manual: bool = Field(default=False)
    note: str | None = None

    location: Location | None = Relationship(back_populates="sessions")
    pause_logs: list["PauseLog"] = Relationship(back_populates="session")


class PauseLog(SQLModel, table=True):
    __tablename__ = "pause_log"

    id: int | None = Field(default=None, primary_key=True)
    session_id: int = Field(foreign_key="study_session.id", index=True)
    pause_start: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    # Null while this pause is still open.
    pause_end: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )

    session: StudySession | None = Relationship(back_populates="pause_logs")


class LocationCreate(SQLModel):
    name: str = Field(min_length=1, max_length=120)
    room: str = Field(default="General Area", min_length=1, max_length=120)
    postcode: str | None = Field(default=None, max_length=16)


class LocationRead(SQLModel):
    id: int
    name: str
    room: str
    postcode: str
    lat: float
    lng: float
    is_custom: bool


class CheckInRequest(SQLModel):
    location_id: int | None = None
    name: str | None = Field(default=None, max_length=120)
    room: str | None = Field(default=None, max_length=120)
    postcode: str | None = Field(default=None, max_length=16)
    desk_number: str | None = Field(default=None, max_length=40)
    note: str | None = None


class CheckoutRequest(SQLModel):
    end_time: datetime | None = None


class ManualSessionCreate(SQLModel):
    location_id: int | None = None
    name: str | None = Field(default=None, max_length=120)
    room: str | None = Field(default=None, max_length=120)
    postcode: str | None = Field(default=None, max_length=16)
    desk_number: str | None = Field(default=None, max_length=40)
    start_time: datetime
    end_time: datetime
    pause_minutes: int = Field(default=0, ge=0)
    note: str | None = None


class SessionUpdate(SQLModel):
    location_id: int | None = None
    desk_number: str | None = Field(default=None, max_length=40)
    start_time: datetime | None = None
    end_time: datetime | None = None
    note: str | None = None
    delete_pause_id: int | None = None
    clear_pauses: bool = False
    pause_minutes: int | None = Field(default=None, ge=0)


class PauseLogRead(SQLModel):
    id: int
    pause_start: datetime
    pause_end: datetime | None = None
    pause_seconds: int | None = None


class SessionRead(SQLModel):
    id: int
    location_id: int
    desk_number: str | None = None
    start_time: datetime
    end_time: datetime | None = None
    status: SessionStatus
    net_seconds: int
    is_manual: bool
    note: str | None = None
    location: LocationRead | None = None
    pause_logs: list[PauseLogRead] = Field(default_factory=list)


class SessionTransitionRead(SessionRead):
    last_pause_seconds: int | None = None


class UnclosedSessionRead(SQLModel):
    id: int
    location_name: str
    room: str
    desk_number: str | None = None
    start_time: datetime
    status: SessionStatus


class CheckInResponse(SQLModel):
    session: SessionRead
    unclosed_sessions: list[UnclosedSessionRead]


class RecentSpotRead(SQLModel):
    location_id: int
    desk_number: str | None = None
    location_name: str
    room: str
