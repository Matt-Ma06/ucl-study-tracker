"""UCL study tracker API."""

from __future__ import annotations

import logging
import mimetypes
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, select

from analytics import router as analytics_router
from database import create_db_and_tables, engine, get_session
from exports import router as export_router
from location_service import create_location_record
from models import Location, LocationCreate, LocationRead
from seed_libraries import seed_libraries
from sessions import router as sessions_router

STATIC_DIR = Path(__file__).resolve().parent / "static"
mimetypes.add_type("image/svg+xml", ".svg")

load_dotenv()

logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_: FastAPI):
    create_db_and_tables()
    with Session(engine) as session:
        inserted = seed_libraries(session)
    logger.info("Database ready. Inserted %s new library locations.", inserted)
    yield


app = FastAPI(title="UCL Study Tracker", lifespan=lifespan)


def verify_pin(
    x_access_pin: str | None = Header(default=None, alias="X-Access-Pin"),
) -> None:
    """Allow all requests when ACCESS_PIN is unset. Otherwise require X-Access-Pin."""
    expected = (os.getenv("ACCESS_PIN") or "").strip()
    if not expected:
        return
    provided = (x_access_pin or "").strip()
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )


api = APIRouter(prefix="/api", dependencies=[Depends(verify_pin)])


@api.post("/auth/verify")
def verify_access() -> dict[str, bool]:
    return {"ok": True}


@api.get("/locations", response_model=list[LocationRead])
def list_locations(
    q: str | None = Query(default=None),
    session: Session = Depends(get_session),
) -> list[Location]:
    statement = select(Location)
    term = (q or "").strip()
    if term:
        pattern = f"%{term}%"
        statement = statement.where(
            Location.name.ilike(pattern)
            | Location.room.ilike(pattern)
            | Location.postcode.ilike(pattern)
        )
    statement = statement.order_by(Location.name, Location.room)
    return list(session.exec(statement).all())


@api.get("/locations/{location_id}", response_model=LocationRead)
def get_location(
    location_id: int,
    session: Session = Depends(get_session),
) -> Location:
    location = session.get(Location, location_id)
    if location is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Location not found")
    return location


@api.post("/locations", response_model=LocationRead, status_code=status.HTTP_201_CREATED)
def create_location(
    body: LocationCreate,
    session: Session = Depends(get_session),
) -> Location:
    location = create_location_record(
        session,
        location_id=None,
        name=body.name,
        room=body.room,
        postcode=body.postcode,
        reject_duplicate=True,
    )
    session.commit()
    session.refresh(location)
    return location


api.include_router(sessions_router)
api.include_router(analytics_router)
api.include_router(export_router)
app.include_router(api)


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.json", include_in_schema=False)
def serve_manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.json",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/static/icon.svg", include_in_schema=False)
def serve_icon() -> FileResponse:
    return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")


@app.get("/favicon.ico", include_in_schema=False)
def serve_favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
