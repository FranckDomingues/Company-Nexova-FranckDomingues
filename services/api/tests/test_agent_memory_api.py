"""Task 24 — POST /agent/query with conversation_id and the manager/admin memory endpoints.

The agent is built with an AgentMemory whose model calls are scripted stubs and whose store is a temporary SQLite
file: no Qdrant, no LLM. The flow itself is tested in tests/pipelines/test_agent_memory.py.
"""

from __future__ import annotations

import sys

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app

agent_router = sys.modules["nexova_agent.router"]
agent_pkg = sys.modules["nexova_agent"]
memory_agent = sys.modules["nexova_agent.memory.agent"]
memory_llm = sys.modules["nexova_agent.memory.llm"]
from nexova_agent.harness import SupportHarness
from nexova_agent.support import SupportScope

memory_store = sys.modules["nexova_agent.memory.store"]

USER = {"id": 7, "user_uuid": "3b0f6a52-5d3c-4a43-9e44-0e8b8ad1a0a1", "is_active": True, "email": "sdr@example.test", "role": "user"}
OTHER = {**USER, "id": 9, "user_uuid": "9c1e2f00-0000-4000-8000-000000000009", "email": "otra@example.test"}
MANAGER = {**USER, "id": 8, "user_uuid": "11111111-2222-4333-8444-555555555555", "email": "marcos@example.test", "role": "manager"}
STATEMENT = "Ese cliente de finanzas siempre pide que le confirmemos por email antes de cerrar un ticket."
FACT = "El cliente de finanzas pide confirmación por email antes de cerrar cualquier ticket."
CHUNK = {"source_document": "hiring-process-sla", "section": "Soporte", "chunk_index": 0, "text": "SLA.", "score": 0.6}


def generate(question, context, memories):
    proposal = memory_llm.MemoryProposal(texto=FACT, categoria="client_preference", linea_negocio="outsourcing_soporte",
                                         motivo="preferencia") if question == STATEMENT else None
    return memory_llm.GeneratedTurn(respuesta="Entendido.", propuesta_memoria=proposal)


def classify(proposal_text, message):
    return memory_llm.ReplyLabel(decision="aprobar" if message.startswith("Sí") else "otro_tema", confianza=0.95, resto="")


@pytest.fixture
def setup(tmp_path):
    store = memory_store.MemoryStore(tmp_path / "memory.sqlite3")
    memory = memory_agent.AgentMemory(store=store, generate=generate, classify=classify)
    agent = agent_pkg.Agent(retrieve=lambda q: [CHUNK], generate_answer=lambda q, c: "unused", no_context_answer="SIN INFO",
                            tracer=agent_pkg.JsonlTracer(tmp_path / "traces.jsonl"), memory=memory,
                            harness=SupportHarness(SupportScope("synthetic", frozenset(f"user:{u['user_uuid']}" for u in (USER, OTHER, MANAGER)),
                                                                documents=frozenset({"hiring-process-sla"}))))
    current = {"user": USER}
    app.dependency_overrides[agent_router.get_agent] = lambda: agent
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    yield TestClient(app), current, store
    app.dependency_overrides.clear()


def test_conversation_cycle_over_http(setup):
    http, current, store = setup
    first = http.post("/agent/query", json={"question": STATEMENT})
    assert first.status_code == 200
    body = first.json()
    assert set(body) == {"answer", "trace_id", "conversation_id"} and "¿Quieres que recuerde esto" in body["answer"]
    second = http.post("/agent/query", json={"question": "Sí, guárdalo.", "conversation_id": body["conversation_id"]})
    assert second.status_code == 200 and second.json()["conversation_id"] == body["conversation_id"]
    assert second.json()["answer"].startswith("Hecho: lo recordaré")
    [memory] = store.active_memories()
    assert memory["approved_by"] == f"user:{USER['user_uuid']}"            # opaque id, never the e-mail
    assert USER["email"] not in str(store.audit_log())


def test_another_user_cannot_approve_someone_elses_proposal(setup):
    http, current, store = setup
    conversation = http.post("/agent/query", json={"question": STATEMENT}).json()["conversation_id"]
    current["user"] = OTHER
    http.post("/agent/query", json={"question": "Sí, guárdalo.", "conversation_id": conversation})
    assert store.active_memories() == [] and store.pending(conversation) is not None


def test_invalid_conversation_id_is_rejected(setup):
    http, _, _ = setup
    response = http.post("/agent/query", json={"question": "¿Qué tal?", "conversation_id": "../../etc"})
    assert response.status_code == 422


def test_memory_endpoints_are_for_managers_and_admins(setup):
    http, current, store = setup
    conversation = http.post("/agent/query", json={"question": STATEMENT}).json()["conversation_id"]
    http.post("/agent/query", json={"question": "Sí, guárdalo.", "conversation_id": conversation})
    assert http.get("/agent/memory").status_code == 403
    assert http.get("/agent/memory/audit").status_code == 403
    current["user"] = MANAGER
    memories = http.get("/agent/memory").json()["memories"]
    assert [m["text"] for m in memories] == [FACT]
    audit = http.get("/agent/memory/audit", params={"conversation_id": conversation}).json()["events"]
    assert [e["event"] for e in audit] == ["proposal_created", "proposal_approved", "memory_written"]
    assert http.get("/agent/memory/audit", params={"conversation_id": "x"}).status_code == 404


def test_memory_endpoints_answer_404_when_memory_is_off(tmp_path):
    agent = agent_pkg.Agent(retrieve=lambda q: [], generate_answer=lambda q, c: "x", no_context_answer="SIN INFO",
                            tracer=agent_pkg.JsonlTracer(tmp_path / "t.jsonl"))
    app.dependency_overrides[agent_router.get_agent] = lambda: agent
    app.dependency_overrides[get_current_user] = lambda: MANAGER
    try:
        assert TestClient(app).get("/agent/memory").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_no_endpoint_writes_memory_directly():
    paths = {(route.path, method) for route in agent_router.router.routes for method in route.methods}
    writes = {p for p in paths if p[1] in {"POST", "PUT", "PATCH", "DELETE"}}
    assert writes == {("/agent/query", "POST")}
