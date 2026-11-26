"""Location cleaning, case-insensitive lookup, and postcode resolution."""

from __future__ import annotations

import re
from urllib.parse import quote

import httpx
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from models import Location

POSTCODE_URL = "https://api.postcodes.io/postcodes/{postcode}"
_WHITESPACE = re.compile(r"\s+")
DEFAULT_ROOM = "General Area"


def clean_label(value: str) -> str:
    """Strip ends and collapse internal whitespace to a single space."""
    return _WHITESPACE.sub(" ", value.strip())


def clean_desk_number(value: str | None) -> str | None:
    """Clean a desk label and uppercase it. ``" b-12 "`` becomes ``"B-12"``."""
    if value is None:
        return None
    cleaned = clean_label(value).upper()
    if not cleaned:
        return None
    if len(cleaned) > 32:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="desk_number is too long",
        )
    return cleaned


def clean_note(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _provided_postcode(postcode: str | None) -> str | None:
    if postcode is None:
        return None
    compact = " ".join(postcode.split())
    return compact or None


def normalize_name_room(name: str, room: str | None) -> tuple[str, str]:
    cleaned_name = clean_label(name)
    cleaned_room = clean_label(room) if room else ""
    if not cleaned_room:
        cleaned_room = DEFAULT_ROOM
    if not cleaned_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Name is required")
    if len(cleaned_name) > 120 or len(cleaned_room) > 120:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Name or room is too long",
        )
    return cleaned_name, cleaned_room


def find_by_name_room(db: Session, name: str, room: str) -> Location | None:
    return db.exec(
        select(Location).where(
            func.lower(Location.name) == name.lower(),
            func.lower(Location.room) == room.lower(),
        )
    ).first()


def find_building(db: Session, name: str) -> Location | None:
    """Earliest saved row whose name matches, ignoring case."""
    return db.exec(
        select(Location)
        .where(func.lower(Location.name) == name.lower())
        .order_by(Location.id)
    ).first()


def resolve_postcode(postcode: str) -> tuple[str, float, float]:
    """Return postcodes.io's canonical postcode plus latitude and longitude."""
    url = POSTCODE_URL.format(postcode=quote(postcode))
    try:
        with httpx.Client(timeout=10.0) as client:
            response = client.get(url)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Postcode service unavailable",
        ) from exc

    if response.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UK postcode")
    if response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Postcode service unavailable",
        )

    payload = response.json()
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Postcode service returned an unexpected response",
        )

    latitude = result.get("latitude")
    longitude = result.get("longitude")
    canonical = result.get("postcode")
    if not isinstance(latitude, (int, float)) or not isinstance(longitude, (int, float)) or not canonical:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Postcode service returned no coordinates",
        )
    normalized = " ".join(str(canonical).split()).upper()
    return normalized, float(latitude), float(longitude)


def create_location_record(
    db: Session,
    *,
    name: str | None,
    room: str | None,
    postcode: str | None,
    location_id: int | None = None,
    reject_duplicate: bool,
) -> Location:
    """Resolve an existing location, or insert one with inherited coordinates.

    ``reject_duplicate`` is for ``POST /locations``. Check-in and manual entry
    reuse a case-insensitive name + room match instead of returning 409.
    """
    if location_id is not None:
        location = db.get(Location, location_id)
        if location is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Location not found")
        return location

    if name is None or not clean_label(name):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="location_id or name is required",
        )

    cleaned_name, cleaned_room = normalize_name_room(name, room)
    building = find_building(db, cleaned_name)
    stored_name = building.name if building is not None else cleaned_name
    existing = find_by_name_room(db, stored_name, cleaned_room)
    if existing is not None:
        if reject_duplicate:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A location with this name and room already exists",
            )
        return existing

    provided = _provided_postcode(postcode)
    if building is not None and provided is None:
        location = Location(
            name=stored_name,
            room=cleaned_room,
            postcode=building.postcode,
            lat=building.lat,
            lng=building.lng,
            is_custom=building.is_custom,
        )
    else:
        if provided is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A postcode is required for a building that is not already saved",
            )
        canonical, latitude, longitude = resolve_postcode(provided)
        location = Location(
            name=stored_name,
            room=cleaned_room,
            postcode=canonical,
            lat=latitude,
            lng=longitude,
            is_custom=True,
        )

    db.add(location)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raced = find_by_name_room(db, stored_name, cleaned_room)
        if raced is not None and not reject_duplicate:
            return raced
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A location with this name and room already exists",
        ) from exc
    return location
