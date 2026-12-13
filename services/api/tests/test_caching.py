"""PERF-04 — TTL cache and invalidation (CACHING_REPORT.md)."""

import inspect

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import cache
from app.cache import TTLCache
from app.incidents import router as incident_router
from app.incidents.database import Base, get_session
from app.incidents.orm import IncidentRecord
from app.main import app


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_ttl_hit_expiry_and_invalidation():
    clock = FakeClock()
    store = TTLCache("t", ttl_seconds=30, clock=clock)
    calls = []
    factory = lambda: calls.append(1) or len(calls)  # noqa: E731
    assert store.get_or_set("k", factory) == 1
    assert store.get_or_set("k", factory) == 1 and store.hits == 1
    clock.now += 29.9
    assert store.get_or_set("k", factory) == 1
    clock.now += 0.2  # past the 30 s TTL
    assert store.get_or_set("k", factory) == 2
    store.invalidate()
    assert store.get_or_set("k", factory) == 3


def test_result_computed_during_a_write_is_not_stored():
    store = TTLCache("t", ttl_seconds=30)

    def slow_read():
        store.invalidate()  # a write lands while the read is still computing
        return "stale"

    assert store.get_or_set("k", slow_read) == "stale"
    assert len(store) == 0
    assert store.get_or_set("k", lambda: "fresh") == "fresh"


def test_ttl_is_mandatory_and_size_is_bounded():
    with pytest.raises(ValueError):
        TTLCache("t", ttl_seconds=0)
    store = TTLCache("t", ttl_seconds=30, max_entries=2)
    for key in "abc":
        store.get_or_set(key, lambda: key)
    assert len(store) == 2


def test_only_shared_unauthenticated_reads_are_cached():
    assert set(cache.REGISTRY) >= {"incidents:list", "incidents:summary"}
    for endpoint in (incident_router.list_incidents, incident_router.incident_summary):
        params = inspect.signature(endpoint).parameters
        assert not {"user", "current", "token"} & set(params), "cached endpoints must not depend on the caller"
    # GET /telemetry/report is role-gated (manager/admin) but its content is the same for every allowed caller:
    # the role only authorizes, and the cache key is the period alone, never the user.
    import app.telemetry.report as telemetry_report
    assert set(cache.REGISTRY) == {"incidents:list", "incidents:summary", "telemetry_report"}
    source = inspect.getsource(telemetry_report.telemetry_report)
    assert "report_cache.get_or_set((start.isoformat(), end.isoformat())" in source
    assert "_user" not in source.split("get_or_set(")[1].split(")")[0]


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def override_session():
        with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as test_client:
        test_client.sessions = sessions
        yield test_client
    app.dependency_overrides.clear()


def body(**changes):
    data = {"title": "VPN down", "description": "Miami office VPN", "category": "technical_failure",
            "origin": "internal", "branch": "miami_office"}
    data.update(changes)
    return data


def test_summary_is_served_from_cache_until_a_write_invalidates_it(client):
    assert client.get("/api/incidents/summary").json()["total"] == 0
    misses = incident_router.INCIDENT_SUMMARY_CACHE.misses
    # A row written behind the API's back is not visible while the entry is fresh (bounded staleness)...
    with client.sessions() as session:
        session.add(IncidentRecord(title="direct", description="x", category="other", status="open",
                                   origin="internal", branch="remote"))
        session.commit()
    assert client.get("/api/incidents/summary").json()["total"] == 0
    assert incident_router.INCIDENT_SUMMARY_CACHE.misses == misses
    # ...but every API write clears it at once.
    created = client.post("/api/incidents", json=body()).json()
    summary = client.get("/api/incidents/summary").json()
    assert summary["total"] == 2 and summary["by_status"]["open"] == 2
    client.patch(f"/api/incidents/{created['id']}/status", json={"status": "in_progress"})
    assert client.get("/api/incidents/summary").json()["by_status"]["in_progress"] == 1


def test_list_cache_is_keyed_by_filters_and_cleared_on_writes(client):
    client.post("/api/incidents", json=body())
    client.post("/api/incidents", json=body(branch="central", title="Payroll cut-off"))
    assert len(client.get("/api/incidents").json()) == 2
    assert [row["branch"] for row in client.get("/api/incidents?branch=central").json()] == ["central"]
    assert len(incident_router.INCIDENT_LIST_CACHE) == 2  # one entry per filter combination
    assert client.get("/api/incidents?branch=central").json()[0]["title"] == "Payroll cut-off"
    assert incident_router.INCIDENT_LIST_CACHE.hits >= 1
    created = client.post("/api/incidents", json=body(branch="central", title="Laptop will not boot")).json()
    assert len(incident_router.INCIDENT_LIST_CACHE) == 0
    assert {row["id"] for row in client.get("/api/incidents?branch=central").json()} >= {created["id"]}
