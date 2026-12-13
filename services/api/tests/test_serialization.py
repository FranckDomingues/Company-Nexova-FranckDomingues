"""SER-03 — serialization contracts (docs/serialization-audit.md).

Guards the audit results: every route declares its response_model, no response schema carries
credentials, unauthenticated auth flows do not echo the e-mail, and list endpoints return their
lighter projections.
"""

import importlib
import inspect

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import hash_password
from app.database import _database_for, get_profiles_table, get_suppliers_table, get_users_table
from app.incidents.database import Base, get_session
from app.main import app, health_check

ROUTER_MODULES = (
    "app.routes.authentication",
    "app.routes.password",
    "app.routes.users",
    "app.routes.suppliers",
    "app.routes.inventory",
    "app.api.routes.incidents",
    "app.incidents.router",
    "app.telemetry.router",
    "app.telemetry.report",
    "nexova_services_reporting",  # services/reporting/router.py, loaded by app.main
)
SENSITIVE_FIELDS = {"password", "hashed_password", "new_password", "current_password", "token", "token_hash"}


def all_routes():
    for name in ROUTER_MODULES:
        yield from (route for route in importlib.import_module(name).router.routes if isinstance(route, APIRoute))


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "serialization.json"
    monkeypatch.setenv("SUPPLIER_DB_PATH", str(path))
    monkeypatch.setenv("JWT_SECRET_KEY", "isolated-test-secret-that-is-long-enough")
    _database_for.cache_clear()
    app.dependency_overrides[get_users_table] = lambda: _database_for(str(path)).table("users")
    app.dependency_overrides[get_profiles_table] = lambda: _database_for(str(path)).table("profiles")
    app.dependency_overrides[get_suppliers_table] = lambda: _database_for(str(path)).table("suppliers")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    def override_session():
        with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    _database_for.cache_clear()


def bearer(client, email="person@example.com", role=None):
    assert client.post("/users", json={"email": email, "password": "strong-password-123", "name": "Ada"}).status_code == 201
    if role:
        users = client.app.dependency_overrides[get_users_table]()
        users.update({"role": role}, lambda doc: doc["email"] == email)
    token = client.post("/auth/login", data={"username": email, "password": "strong-password-123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_every_route_declares_response_model_in_its_decorator():
    routes = list(all_routes())
    assert len(routes) == 38
    for route in routes:
        source = inspect.getsource(route.endpoint)
        decorator = source[: source.index("def ")]
        assert "response_model=" in decorator, f"{sorted(route.methods)} {route.path} has no explicit response_model"
    assert "response_model=" in inspect.getsource(health_check).split("def ")[0]


def test_no_response_schema_exposes_credentials(client):
    spec = client.get("/openapi.json").json()
    schemas = spec["components"]["schemas"]

    def refs(node):
        if isinstance(node, dict):
            if "$ref" in node:
                yield node["$ref"].rsplit("/", 1)[-1]
            for value in node.values():
                yield from refs(value)
        elif isinstance(node, list):
            for value in node:
                yield from refs(value)

    pending = [
        name
        for path in spec["paths"].values()
        for operation in path.values()
        for status, response in operation.get("responses", {}).items()
        if status.startswith("2")
        for name in refs(response)
    ]
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        properties = schemas[name].get("properties", {})
        assert not SENSITIVE_FIELDS & set(properties), f"{name} exposes {SENSITIVE_FIELDS & set(properties)}"
        pending.extend(refs(schemas[name]))
    assert "RegisteredUser" in seen and "ProfileOut" in seen


def test_unauthenticated_auth_flows_do_not_echo_email(client):
    registered = client.post("/users", json={"email": "person@example.com", "password": "strong-password-123"})
    assert registered.status_code == 201
    assert set(registered.json()) == {"id", "role", "is_active", "created_at"}

    login = client.post("/auth/login", data={"username": "person@example.com", "password": "strong-password-123"})
    assert set(login.json()) == {"access_token", "token_type"}

    forgot = client.post("/auth/forgot-password", json={"email": "person@example.com"})
    assert forgot.status_code == 200 and set(forgot.json()) == {"detail"}
    assert "person@example.com" not in forgot.text

    reset = client.post("/auth/reset-password", json={"token": "x" * 43, "new_password": "another-password-123"})
    assert "person@example.com" not in reset.text and set(reset.json()) == {"detail"}


def test_auth_me_returns_own_email_and_flat_profile(client):
    headers = bearer(client)
    me = client.get("/auth/me", headers=headers).json()
    assert set(me.pop("user_uuid")) <= set("0123456789abcdef-")
    assert me == {"email": "person@example.com", "role": "user", "profile": {"name": "Ada", "phone": None, "address": None}}
    assert client.get("/profiles/me", headers=headers).json() == {"name": "Ada", "phone": None, "address": None}
    updated = client.put("/profiles/me", headers=headers, json={"name": "Ada L.", "phone": "1", "address": None})
    assert updated.json() == {"name": "Ada L.", "phone": "1", "address": None}


def test_user_reads_return_only_the_public_projection(client):
    headers = bearer(client, role="admin")
    users = client.get("/users", headers=headers).json()
    assert [set(user) for user in users] == [{"id", "email", "is_active", "role", "created_at"}]
    detail = client.get(f"/users/{users[0]['id']}", headers=headers)
    assert set(detail.json()) == {"id", "email", "is_active", "role", "created_at"}
    assert "hashed_password" not in detail.text and "user_uuid" not in detail.text


def test_supplier_list_is_lighter_than_detail(client):
    headers = bearer(client, role="manager")
    payload = {"name": "Acme", "country": "Spain", "categories": ["ats_software"], "monthly_rate": 10,
               "currency": "EUR", "status": "active", "notes": "internal note"}
    created = client.post("/suppliers", json=payload, headers=headers).json()
    assert {"notes", "updated_at"} <= set(created)
    rows = client.get("/suppliers", headers=headers).json()
    assert not {"notes", "updated_at"} & set(rows[0])
    # The output schema is not the input schema: server-owned fields are rejected on write.
    assert client.post("/suppliers", json={**payload, "id": 99}, headers=headers).status_code == 422


def test_incident_list_is_lighter_than_detail(client):
    body = {"title": "Access failure", "description": "Long text", "category": "technical_failure",
            "origin": "customer", "branch": "central"}
    created = client.post("/api/incidents", json=body).json()
    assert {"description", "updated_at"} <= set(created)
    rows = client.get("/api/incidents").json()
    assert set(rows[0]) == {"id", "title", "category", "status", "origin", "branch", "created_at"}
    summary = client.get("/api/incidents/summary").json()
    assert set(summary) == {"total", "by_status", "by_category", "by_origin", "by_branch"}
    assert client.post("/api/incidents", json={**body, "id": 5}).status_code == 400
