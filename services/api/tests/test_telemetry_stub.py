import logging
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.telemetry.config import DEFAULT_TELEMETRY_ENDPOINT, telemetry_endpoint


def event(event_type="page_viewed", **changes):
    base = {"eventId": str(uuid4()), "timestamp": "2026-12-12T10:15:30.123Z", "sessionId": str(uuid4()),
            "userId": str(uuid4()), "event_type": event_type, "schemaVersion": "1.0.0", "requestId": str(uuid4()),
            "source": "backoffice_web", "environment": "development", "appVersion": "dev",
            "properties": {"route_section": "products"}}
    base.update(changes)
    return base


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


def test_stub_counts_and_logs_event_types(client, caplog):
    logger = logging.getLogger("api.telemetry")
    logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="api.telemetry"):
            response = client.post("/telemetry/events", json={"events": [event(), event("outbound_order_created")]})
    finally:
        logger.propagate = False
    assert response.status_code == 200 and response.json() == {"received": 2}
    assert "received 2 events: page_viewed, outbound_order_created" in caplog.text


@pytest.mark.parametrize("bad", [
    {"events": []},
    {"events": [event(event_type="OutboundOrder")]},
    {"events": [event(timestamp="2026-12-12 10:15")]},
    {"events": [event(email="a@b.c")]},
    {"events": [{k: v for k, v in event().items() if k != "requestId"}]},
    {"events": [event(userId="person@example.com")]},
    [event()],
])
def test_stub_rejects_malformed_envelopes(client, bad):
    assert client.post("/telemetry/events", json=bad).status_code == 422


def test_anonymous_events_are_allowed(client):
    response = client.post("/telemetry/events", json={"events": [event(userId=None)]})
    assert response.json() == {"received": 1}


def test_endpoint_is_read_from_the_environment(monkeypatch):
    monkeypatch.delenv("TELEMETRY_ENDPOINT", raising=False)
    assert telemetry_endpoint() == DEFAULT_TELEMETRY_ENDPOINT
    monkeypatch.setenv("TELEMETRY_ENDPOINT", "https://example.test/telemetry/events")
    assert telemetry_endpoint() == "https://example.test/telemetry/events"
