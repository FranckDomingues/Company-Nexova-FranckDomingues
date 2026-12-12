"""Incident-manager persistence: SQLite by default, any SQLAlchemy URL via INCIDENTS_DATABASE_URL.

DATABASE_URL is deliberately NOT used here: in the monorepo it belongs to the inventory PostgreSQL
(allowlist-guarded). Incidents keep their own store so their tests and seed never touch inventory data.
"""
import os
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "incidents.db"


class Base(DeclarativeBase):
    pass


@lru_cache(maxsize=8)
def engine_for(url: str):
    options = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=options, future=True)


def database_url() -> str:
    return os.environ.get("INCIDENTS_DATABASE_URL", "").strip() or f"sqlite:///{DEFAULT_DB}"


def get_session_factory():
    return sessionmaker(bind=engine_for(database_url()), expire_on_commit=False)


def get_session():
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def create_schema() -> None:
    from app.incidents.orm import IncidentRecord  # noqa: F401
    url = database_url()
    if url == f"sqlite:///{DEFAULT_DB}":
        DEFAULT_DB.parent.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(engine_for(url))
