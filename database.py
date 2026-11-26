"""Database engine that switches between local SQLite and cloud PostgreSQL."""

from __future__ import annotations

import os
from collections.abc import Iterator

from dotenv import load_dotenv
from sqlalchemy.engine.url import make_url
from sqlmodel import Session, SQLModel, create_engine

load_dotenv()

SQLITE_URL = "sqlite:///./study.db"


def normalize_database_url(raw: str | None) -> str:
    """Use SQLite when DATABASE_URL is unset, and rewrite postgres:// for SQLAlchemy 2."""
    url = (raw or "").strip()
    if not url:
        return SQLITE_URL
    # "postgresql://" does not start with "postgres://", so this only rewrites the short scheme.
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


def engine_kwargs(url: str) -> dict:
    """SQLite needs check_same_thread; PostgreSQL needs pre-ping for sleeping cloud connections."""
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    if url.startswith("postgresql"):
        return {"pool_pre_ping": True}
    return {}


def with_postgres_driver(url: str) -> str:
    """Use psycopg2 for a generic postgresql URL.

    SQLAlchemy 2.0 treats ``postgresql://`` as psycopg2. SQLAlchemy 2.1 defaults that
    scheme to psycopg v3, which is not the driver installed by psycopg2-binary.
    """
    parsed = make_url(url)
    if parsed.drivername == "postgresql":
        parsed = parsed.set(drivername="postgresql+psycopg2")
        return parsed.render_as_string(hide_password=False)
    return url


DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL"))
engine = create_engine(with_postgres_driver(DATABASE_URL), **engine_kwargs(DATABASE_URL))


def create_db_and_tables() -> None:
    # Import after models are defined so metadata is populated without a circular import.
    import models  # noqa: F401

    SQLModel.metadata.create_all(engine)


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
