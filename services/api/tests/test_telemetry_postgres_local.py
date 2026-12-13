"""telemetry_events on a REAL PostgreSQL — LOCAL ONLY (never Supabase).

Opt-in: TELEMETRY_PG_LOCAL_URL=postgresql+psycopg2://user:pass@127.0.0.1:<port>/<db> with
infra/migrations/0003_telemetry_events.sql already applied. Any non-local host is refused. Rows written here
cannot be deleted (the table is append-only), so use a throw-away database.
"""

import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event as sa_event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from app.main import app
from app.sql_database import get_db
from tests.test_telemetry_storage import ERROR, INBOUND, event

RAW_URL = os.environ.get("TELEMETRY_PG_LOCAL_URL", "").strip()
pytestmark = pytest.mark.skipif(not RAW_URL, reason="set TELEMETRY_PG_LOCAL_URL to a local PostgreSQL to run")


@pytest.fixture(scope="module")
def engine():
    url = make_url(RAW_URL)
    if url.get_backend_name() != "postgresql" or url.host not in {"127.0.0.1", "localhost"}:
        pytest.fail("Refusing: TELEMETRY_PG_LOCAL_URL must be a local PostgreSQL")
    return create_engine(url)


def test_table_has_the_eight_columns_three_indexes_and_rls(engine):
    with engine.connect() as conn:
        columns = conn.execute(text("""SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns
            WHERE table_schema='public' AND table_name='telemetry_events' ORDER BY ordinal_position""")).all()
        indexes = dict(conn.execute(text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename='telemetry_events'")).all())
        rls = conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname='telemetry_events'")).scalar()
    assert [(c[0], c[1]) for c in columns] == [("id", "uuid"), ("timestamp", "timestamp with time zone"), ("service", "text"),
        ("event_type", "text"), ("level", "text"), ("value", "numeric"), ("message", "text"), ("tags", "jsonb")]
    assert "gen_random_uuid()" in columns[0][3] and "'info'" in columns[4][3] and "'{}'" in columns[7][3]
    assert {"ix_telemetry_events_timestamp", "ix_telemetry_events_event_type", "ix_telemetry_events_tags"} <= set(indexes)
    assert "USING gin (tags)" in indexes["ix_telemetry_events_tags"]
    assert rls is True


def test_mixed_batch_is_stored_with_one_insert_and_is_queryable_by_tags(engine):
    statements = []
    sa_event.listen(engine, "before_cursor_execute", lambda *a: statements.append(a[2]))
    marker = str(uuid4())

    def db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = db
    try:
        with TestClient(app) as client:
            batch = [event("inbound_order_created", INBOUND, requestId=marker), event("frontend_error_captured", ERROR),
                     event("made_up_event", {}), event()]
            response = client.post("/telemetry/events", json={"events": batch})
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert response.json() == {"received": 4, "stored": 3, "rejected": 1}
    assert len([s for s in statements if s.lstrip().upper().startswith("INSERT")]) == 1
    with engine.connect() as conn:
        row = conn.execute(text("""SELECT service, level, value, tags->>'office', tags->'_envelope'->>'requestId'
            FROM telemetry_events WHERE tags @> CAST(:probe AS jsonb)"""), {"probe": f'{{"_envelope": {{"requestId": "{marker}"}}}}'}).one()
    assert tuple(row[:2]) == ("backoffice", "info") and float(row[2]) == 3 and row[3] == "valencia" and row[4] == marker


@pytest.mark.parametrize("statement", [
    "UPDATE telemetry_events SET level = 'error'",
    "DELETE FROM telemetry_events",
    "TRUNCATE telemetry_events",
])
def test_rows_are_immutable(engine, statement):
    with engine.connect() as conn:
        with pytest.raises(DBAPIError, match="append-only"):
            conn.execute(text(statement))
        conn.rollback()
