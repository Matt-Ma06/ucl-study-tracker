"""Idempotent seed data for UCL libraries and study spaces.

Coordinates are building points, not shared postcode centroids. Main Library and
Science Library both use WC1E 6BT, so their latitudes and longitudes are kept apart.
"""

from __future__ import annotations

from typing import TypedDict

from sqlalchemy import func
from sqlmodel import Session, select

from models import Location

DEFAULT_ROOM = "General Area"


class LibrarySeed(TypedDict):
    name: str
    room: str
    postcode: str
    lat: float
    lng: float
    is_custom: bool


UCL_LIBRARIES: tuple[LibrarySeed, ...] = (
    {
        "name": "Main Library",
        "room": DEFAULT_ROOM,
        "postcode": "WC1E 6BT",
        "lat": 51.5247213,
        "lng": -0.1335825,
        "is_custom": False,
    },
    {
        "name": "Science Library",
        "room": DEFAULT_ROOM,
        "postcode": "WC1E 6BT",
        "lat": 51.5233882,
        "lng": -0.1328162,
        "is_custom": False,
    },
    {
        "name": "Cruciform Hub",
        "room": DEFAULT_ROOM,
        "postcode": "WC1E 6AE",
        "lat": 51.5240716,
        "lng": -0.1351263,
        "is_custom": False,
    },
    {
        "name": "Student Centre",
        "room": DEFAULT_ROOM,
        "postcode": "WC1H 0AW",
        "lat": 51.5247733,
        "lng": -0.1325691,
        "is_custom": False,
    },
    {
        "name": "IOE Library",
        "room": DEFAULT_ROOM,
        "postcode": "WC1H 0AL",
        "lat": 51.5230684,
        "lng": -0.1280751,
        "is_custom": False,
    },
    {
        "name": "Bartlett Library",
        "room": DEFAULT_ROOM,
        "postcode": "WC1H 0NN",
        "lat": 51.5268702,
        "lng": -0.1298614,
        "is_custom": False,
    },
    {
        "name": "Senate House Hub",
        "room": DEFAULT_ROOM,
        "postcode": "WC1E 7HU",
        "lat": 51.5210016,
        "lng": -0.1282341,
        "is_custom": False,
    },
    {
        "name": "Language & Speech Science Library",
        "room": DEFAULT_ROOM,
        "postcode": "WC1N 1PF",
        "lat": 51.5258614,
        "lng": -0.1227806,
        "is_custom": False,
    },
    {
        "name": "Institute of Archaeology Library",
        "room": DEFAULT_ROOM,
        "postcode": "WC1H 0PY",
        "lat": 51.5249163,
        "lng": -0.1316126,
        "is_custom": False,
    },
    {
        "name": "SSEES Library",
        "room": DEFAULT_ROOM,
        "postcode": "WC1H 0BW",
        "lat": 51.5253173,
        "lng": -0.1317466,
        "is_custom": False,
    },
)


def seed_libraries(session: Session) -> int:
    """Insert missing preset libraries. Rows that already match name + room are skipped."""
    inserted = 0
    for library in UCL_LIBRARIES:
        existing = session.exec(
            select(Location.id).where(
                func.lower(Location.name) == library["name"].lower(),
                func.lower(Location.room) == library["room"].lower(),
            )
        ).first()
        if existing is not None:
            continue
        session.add(Location(**library))
        inserted += 1
    session.commit()
    return inserted


if __name__ == "__main__":
    from database import create_db_and_tables, engine

    create_db_and_tables()
    with Session(engine) as session:
        created = seed_libraries(session)
    print(f"Inserted {created} libraries")
