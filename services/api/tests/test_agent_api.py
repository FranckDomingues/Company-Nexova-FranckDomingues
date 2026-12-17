"""POST /agent/query and GET /agent/traces/{id} (task 21): the router only invokes the compiled graph.

The agent is built with stub retrieve/generate functions and a temporary trace file: no Qdrant, no LLM.
"""

from __future__ import annotations

import inspect
import sys

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app

agent_router = sys.modules["nexova_agent.router"]
agent_pkg = sys.modules["nexova_agent"]

USER = {"id": 7, "user_uuid": "3b0f6a52-5d3c-4a43-9e44-0e8b8ad1a0a1", "is_active": True, "email": "sdr@example.test", "role": "user"}
MANAGER = {**USER, "id": 8, "email": "marcos@example.test", "role": "manager"}
CHUNK = {"source_document": "pricing-model", "section": "Formación corporativa", "chunk_index": 2,
         "text": "Programa de 8 semanas: desde 6.200 USD.", "score": 0.667}
ANSWER = "Desde 6.200 USD.\nFuente: pricing-model · Formación corporativa"


class Stubs:
    def __init__(self):
        self.context, self.fail, self.retrieved = [CHUNK], False, []

    def retrieve(self, question):
        self.retrieved.append(question)
        return list(self.context)

    def generate(self, question, context):
        if self.fail:
            raise RuntimeError("connection refused to llm.internal:443 (api_key=sk-test-should-not-leak)")
        return ANSWER


class NotFoundIncidents:
    """Stands in for the agent's MCP incident tool: every ticket is unknown (the MCP client is tested elsewhere)."""
    name = "incident_lookup"

    def lookup(self, request):
        return sys.modules["nexova_agent.tools.incidents"].IncidentLookupOutput(status="not_found", mcp_tool="get_incident")


@pytest.fixture
def setup(tmp_path):
    stubs = Stubs()
    tool = NotFoundIncidents()
    agent = agent_pkg.Agent(harness=False, retrieve=stubs.retrieve, generate_answer=stubs.generate, no_context_answer="SIN INFO",
                            tracer=agent_pkg.JsonlTracer(tmp_path / "traces.jsonl"), incidents_tool=tool)
    app.dependency_overrides[agent_router.get_agent] = lambda: agent
    app.dependency_overrides[get_current_user] = lambda: USER
    yield TestClient(app), stubs, agent
    app.dependency_overrides.clear()


def test_answers_with_the_generated_text_and_a_trace_id(setup):
    http, stubs, agent = setup
    response = http.post("/agent/query", json={"question": "¿Cuánto cuesta un programa de 8 semanas?"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"answer", "trace_id"} and body["answer"] == ANSWER
    assert [e["event"] for e in agent.trace(body["trace_id"])][-1] == "run_finished"
    assert "score" not in response.text and "chunk_index" not in response.text


def test_no_context_is_an_honest_answer(setup):
    http, stubs, _ = setup
    stubs.context = []
    response = http.post("/agent/query", json={"question": "¿Cuál es la capital de Francia?"})
    assert response.status_code == 200 and response.json()["answer"] == "SIN INFO"


def test_empty_question_is_rejected_by_the_graph_with_a_clear_message(setup):
    http, stubs, agent = setup
    response = http.post("/agent/query", json={"question": "   "})
    assert response.status_code == 422
    body = response.json()
    assert body["detail"].startswith("La pregunta está vacía") and stubs.retrieved == []
    assert [e["node"] for e in agent.trace(body["trace_id"]) if e["event"] == "node"] == ["receive_question"]


def test_node_failure_returns_a_clear_error_without_internals(setup):
    http, stubs, agent = setup
    stubs.fail = True
    response = http.post("/agent/query", json={"question": "¿Cuánto cuesta un programa de 8 semanas?"})
    assert response.status_code == 503
    body = response.json()
    assert body["detail"] == "El agente no está disponible en este momento. Inténtalo de nuevo más tarde."
    for leak in ("Traceback", "RuntimeError", "llm.internal", "sk-test", "generate"):
        assert leak not in response.text
    assert agent.trace(body["trace_id"])[-1]["failed_node"] == "generate"     # the cause stays in the trace


def test_requires_a_signed_in_user():
    response = TestClient(app).post("/agent/query", json={"question": "¿Cuánto cuesta?"})
    assert response.status_code == 401


def test_rejects_extra_fields(setup):
    http, _, _ = setup
    assert http.post("/agent/query", json={"question": "¿Precio?", "history": []}).status_code == 422


def test_trace_endpoint_is_for_managers_and_shows_nodes_and_checkpoints(setup):
    http, _, _ = setup
    trace_id = http.post("/agent/query", json={"question": "¿Cuánto cuesta un programa de 8 semanas?"}).json()["trace_id"]
    assert http.get(f"/agent/traces/{trace_id}").status_code == 403
    app.dependency_overrides[get_current_user] = lambda: MANAGER
    body = http.get(f"/agent/traces/{trace_id}").json()
    assert [e["node"] for e in body["events"] if e["event"] == "node"] == ["receive_question", "plan_sources", "retrieve", "generate", "respond"]
    assert body["events"][-1]["sources"] == ["rag"]
    assert [c["next"] for c in reversed(body["checkpoints"])] == [["__start__"], ["receive_question"], ["plan_sources"], ["retrieve"],
                                                                   ["generate"], ["respond"], []]
    assert http.get("/agent/traces/" + "0" * 32).status_code == 404
    assert http.get("/agent/traces/../../etc").status_code == 404


def test_ticket_questions_go_through_the_tool(setup):
    http, stubs, _ = setup
    response = http.post("/agent/query", json={"question": "¿En qué estado está el ticket 482?"})
    assert response.status_code == 200
    assert response.json()["answer"].startswith("No encuentro la incidencia #482") and stubs.retrieved == []


def test_router_contains_no_retrieval_or_generation_logic():
    source = inspect.getsource(agent_router)
    for forbidden in ("retrieve(", "generate_answer(", "qdrant", "embed(", "rag_pipeline", ".query(", "httpx", "/api/incidents"):
        assert forbidden not in source
    assert "agent.run(" in source
