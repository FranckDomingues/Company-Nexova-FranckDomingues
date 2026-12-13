"""POST /telemetry/events (storage phase): per-event validation, partial acceptance, one bulk INSERT.

Runs on an in-memory SQLite copy of telemetry_events (CI has no PostgreSQL). The PostgreSQL-only guarantees
(immutability trigger, GIN index, RLS) are covered by tests/test_telemetry_postgres_local.py.
"""

import json
import logging
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event as sa_event, select, text
from sqlalchemy.pool import StaticPool
from sqlmodel import Session

from app.main import app
from app.sql_database import get_db
from app.telemetry.config import DEFAULT_TELEMETRY_ENDPOINT, telemetry_endpoint
from app.telemetry.contract import SUPPORTED_KEYWORDS, contract_errors, event_schemas, used_keywords
from app.telemetry.storage import LEVELS, VALUE_FIELDS, telemetry_events

USER = "d67bdd0d-dd09-49c9-9fc3-8aac1130217d"
REPO = Path(__file__).resolve().parents[3]


def event(event_type="page_viewed", properties=None, **changes):
    base = {"eventId": str(uuid4()), "timestamp": "2026-12-12T10:15:30.123Z", "sessionId": str(uuid4()),
            "userId": USER, "event_type": event_type, "schemaVersion": "1.0.0", "requestId": str(uuid4()),
            "source": "backoffice_web", "environment": "development", "appVersion": "dev",
            "properties": properties if properties is not None else
            {"route_section": "products", "previous_section": None, "ui_language": "es", "viewport_class": "desktop"}}
    base.update(changes)
    return base


INBOUND = {"office": "valencia", "product_id": 9, "product_category": "certification", "programme_id": "ventas-b2b",
           "quantity": 3, "currency": "EUR", "order_id": 41, "supplier_id": 4, "unit_cost_minor": 1500,
           "total_cost_minor": 4500, "stock_after": 7}
ERROR = {"error_name": "TypeError", "message_fingerprint": "a1b2c3d4e5f60718", "source_file": "main.js", "line": 12,
         "column": 4, "route_section": "inbound_order", "suppressed_count": 0}


@pytest.fixture
def store():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as conn:
        conn.execute(text("""CREATE TABLE telemetry_events (
            id CHAR(32) PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))), "timestamp" DATETIME NOT NULL,
            service TEXT NOT NULL, event_type TEXT NOT NULL, level TEXT NOT NULL DEFAULT 'info',
            value NUMERIC, message TEXT, tags JSON NOT NULL DEFAULT '{}')"""))
    statements: list[str] = []
    sa_event.listen(engine, "before_cursor_execute", lambda *a: statements.append(a[2]))

    def db():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_db] = db
    with TestClient(app) as client:
        yield client, engine, statements
    app.dependency_overrides.pop(get_db, None)


def rows(engine):
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(select(telemetry_events).order_by(text("rowid")))]


def test_valid_batch_is_stored_with_one_insert(store):
    client, engine, statements = store
    response = client.post("/telemetry/events", json={"events": [event(), event("inbound_order_created", INBOUND),
                                                                 event("frontend_error_captured", ERROR)]})
    assert response.status_code == 200
    assert response.json() == {"received": 3, "stored": 3, "rejected": 0}
    inserts = [s for s in statements if s.lstrip().upper().startswith("INSERT")]
    assert len(inserts) == 1 and inserts[0].count("?") >= 3 * 7  # one multi-row INSERT ... VALUES (...), (...), (...)
    stored = rows(engine)
    assert [r["event_type"] for r in stored] == ["page_viewed", "inbound_order_created", "frontend_error_captured"]
    assert [r["service"] for r in stored] == ["backoffice"] * 3
    assert [r["level"] for r in stored] == ["info", "info", "error"]
    assert float(stored[1]["value"]) == 3 and stored[0]["value"] is None
    assert stored[1]["message"] == "inbound_order_created · office=valencia · product_id=9 · quantity=3 · currency=EUR"


def test_tags_keep_the_allowlisted_properties_and_the_envelope(store):
    client, engine, _ = store
    raw = event("inbound_order_created", INBOUND)
    client.post("/telemetry/events", json={"events": [raw]})
    tags = rows(engine)[0]["tags"]
    tags = json.loads(tags) if isinstance(tags, str) else tags
    envelope = tags.pop("_envelope")
    assert tags == INBOUND
    assert envelope == {"eventId": raw["eventId"], "sessionId": raw["sessionId"], "userId": USER, "schemaVersion": "1.0.0",
                        "requestId": raw["requestId"], "source": "backoffice_web", "environment": "development", "appVersion": "dev"}


@pytest.mark.parametrize("bad, reason", [
    (event(event_type="OutboundOrder"), "event_type pattern"),
    (event(timestamp="2026-12-12 10:15"), "naive timestamp"),
    (event(email="a@b.c"), "extra envelope key"),
    ({k: v for k, v in event().items() if k != "requestId"}, "missing requestId"),
    (event(userId="person@example.com"), "e-mail as userId"),
    (event("made_up_event", {}), "not in the catalogue"),
    (event(properties={"route_section": "products", "previous_section": None, "ui_language": "es",
                       "viewport_class": "desktop", "email": "x"}), "key outside the allowlist"),
    (event("inbound_order_created", {**INBOUND, "currency": "USD"}), "office/currency rule"),
    (event("inbound_order_created", {k: v for k, v in INBOUND.items() if k != "programme_id"}), "required property"),
    (event("inbound_order_created", INBOUND, source="api"), "wrong source for the event"),
    (event("inbound_order_created", INBOUND, sessionId=None), "non-null sessionId"),
    ("not an object", "not an object"),
])
def test_invalid_events_are_rejected_one_by_one_and_the_rest_is_stored(store, bad, reason):
    client, engine, _ = store
    response = client.post("/telemetry/events", json={"events": [event(), bad, event("inbound_order_created", INBOUND)]})
    assert response.status_code == 200, reason
    assert response.json() == {"received": 3, "stored": 2, "rejected": 1}, reason
    assert [r["event_type"] for r in rows(engine)] == ["page_viewed", "inbound_order_created"]


def test_all_invalid_batch_inserts_nothing(store):
    client, engine, statements = store
    response = client.post("/telemetry/events", json={"events": [event("made_up_event", {})]})
    assert response.json() == {"received": 1, "stored": 0, "rejected": 1}
    assert not [s for s in statements if s.lstrip().upper().startswith("INSERT")] and rows(engine) == []


@pytest.mark.parametrize("body", [{"events": "x"}, {"evts": []}, [event()], {"events": [event()] * 101}])
def test_unparseable_envelope_is_a_422(store, body):
    assert store[0].post("/telemetry/events", json=body).status_code == 422


def test_rejections_are_logged_without_values(store, caplog):
    client, _, _ = store
    logger = logging.getLogger("api.telemetry")
    logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="api.telemetry"):
            client.post("/telemetry/events", json={"events": [event(userId="person@example.com"), event()]})
    finally:
        logger.propagate = False
    assert "received 2, stored 1, rejected 1: page_viewed" in caplog.text
    assert "#0 page_viewed" in caplog.text and "person@example.com" not in caplog.text


def test_storage_failure_is_a_503_so_the_frontend_retries(store):
    client, engine, _ = store
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE telemetry_events"))
    assert client.post("/telemetry/events", json={"events": [event()]}).status_code == 503


def test_anonymous_events_are_allowed(store):
    response = store[0].post("/telemetry/events", json={"events": [event(userId=None)]})
    assert response.json() == {"received": 1, "stored": 1, "rejected": 0}


def test_contract_validator_covers_every_schema_keyword_and_example():
    assert used_keywords() <= SUPPORTED_KEYWORDS
    for name, schema in event_schemas().items():
        for example in schema.get("examples", []):
            assert contract_errors(example) == [], name


def test_api_schema_copy_matches_the_plan():
    docs = (REPO / "docs/telemetry/event-schemas.json").read_text(encoding="utf-8")
    copy = (REPO / "services/api/app/telemetry/event-schemas.json").read_text(encoding="utf-8")
    assert copy == docs


def test_level_and_value_mappings_only_use_catalogued_events_and_properties():
    schemas = event_schemas()
    assert set(LEVELS) <= set(schemas)
    for name, field in VALUE_FIELDS.items():
        prop = schemas[name]["properties"]["properties"]["properties"][field]
        assert set(prop["type"] if isinstance(prop["type"], list) else [prop["type"]]) & {"integer", "number"}, name


def test_endpoint_is_read_from_the_environment(monkeypatch):
    monkeypatch.delenv("TELEMETRY_ENDPOINT", raising=False)
    assert telemetry_endpoint() == DEFAULT_TELEMETRY_ENDPOINT
    monkeypatch.setenv("TELEMETRY_ENDPOINT", "https://example.test/telemetry/events")
    assert telemetry_endpoint() == "https://example.test/telemetry/events"


def _plan_table(marker):
    plan = (REPO / "docs/telemetry/telemetry-plan.md").read_text(encoding="utf-8")
    block = plan.split(f"<!-- STORAGE:{marker} -->")[1].split(f"<!-- /STORAGE:{marker} -->")[0]
    lines = [line for line in block.strip().splitlines()[2:] if line.startswith("|")]
    return {cells[0].strip("` "): cells[1].strip("` ") for cells in (line.strip("|").split("|") for line in lines)}


def test_storage_mapping_matches_the_plan_section_13():
    assert _plan_table("LEVELS") == LEVELS
    assert _plan_table("VALUES") == VALUE_FIELDS
