"""Task 22 — the incident tool, the source planner and the RAG/tool routing of the agent.

The tool talks to an httpx.MockTransport that behaves like GET /api/incidents[/{id}] of services/api (the live run
against the real Incident Manager is in docs/evidence/ai-eng-langgraph-agent-tools/). No network.

    python -m pytest tests/pipelines/test_agent_tools.py
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytest.importorskip("langgraph")
import httpx  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
if "nexova_agent" not in sys.modules:
    init = REPO / "services" / "agent" / "__init__.py"
    spec = importlib.util.spec_from_file_location("nexova_agent", init, submodule_search_locations=[str(init.parent)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
agent_pkg = sys.modules["nexova_agent"]
from nexova_agent.answers import describe_incidents  # noqa: E402
from nexova_agent.planner import plan_sources  # noqa: E402
from nexova_agent.tools.incidents import TIMEOUT_SECONDS, IncidentLookupInput, IncidentsTool  # noqa: E402

TICKETS = [
    {"id": 14, "title": "Queja por retraso en la terna", "category": "client_complaint", "status": "open", "origin": "customer",
     "branch": "miami_office", "created_at": "2026-12-12T10:00:00Z"},
    {"id": 13, "title": "Factura duplicada", "category": "process_error", "status": "open", "origin": "internal",
     "branch": "miami_office", "created_at": "2026-12-11T10:00:00Z"},
    {"id": 12, "title": "Candidato no se presentó", "category": "candidate_issue", "status": "in_progress", "origin": "customer",
     "branch": "valencia_operations", "created_at": "2026-12-10T09:00:00Z"},
]
DETAIL = {**TICKETS[2], "description": "El candidato no acudió a la entrevista final.", "updated_at": "2026-12-12T16:30:00Z"}


class FakeIncidentManager:
    """GET-only stand-in for the Incident Manager routes; records every request the tool makes."""

    def __init__(self, mode: str = "ok"):
        self.mode, self.requests = mode, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.mode == "timeout":
            raise httpx.ReadTimeout("read timed out", request=request)
        if self.mode == "down":
            raise httpx.ConnectError("connection refused", request=request)
        if self.mode == "500":
            return httpx.Response(500, json={"message": "An unexpected server error occurred."})
        if self.mode == "garbage":
            return httpx.Response(200, json={"unexpected": True})
        if request.url.path == "/api/incidents/12":
            return httpx.Response(200, json=DETAIL)
        if request.url.path.startswith("/api/incidents/"):
            return httpx.Response(404, json={"detail": "Incident not found."})
        rows = [t for t in TICKETS if all(t[k] == v for k, v in request.url.params.items())]
        return httpx.Response(200, json=rows)


def tool(manager, **kwargs):
    return IncidentsTool(base_url="http://incidents.test", transport=httpx.MockTransport(manager), **kwargs)


# ------------------------------------------------------------------ tool contract
def test_lookup_by_id_returns_the_typed_ticket_from_the_incident_manager():
    manager = FakeIncidentManager()
    out = tool(manager).lookup(IncidentLookupInput(incident_id=12))
    assert out.status == "ok" and out.total_matches == 1
    assert out.incidents[0].status == "in_progress" and out.incidents[0].branch == "valencia_operations"
    assert [(r.method, r.url.path) for r in manager.requests] == [("GET", "/api/incidents/12")]


def test_filters_become_query_parameters_and_limit_caps_the_result():
    manager = FakeIncidentManager()
    out = tool(manager).lookup(IncidentLookupInput(status="open", branch="miami_office", limit=1))
    assert dict(manager.requests[0].url.params) == {"status": "open", "branch": "miami_office"}
    assert out.total_matches == 2 and [i.id for i in out.incidents] == [14]


def test_the_tool_is_read_only():
    manager = FakeIncidentManager()
    t = tool(manager)
    for request in (IncidentLookupInput(incident_id=12), IncidentLookupInput(incident_id=999), IncidentLookupInput(status="open")):
        t.lookup(request)
    assert {r.method for r in manager.requests} == {"GET"}
    assert not any(hasattr(IncidentsTool, name) for name in ("create", "update", "delete", "patch", "post"))


def test_the_timeout_is_explicit_and_numeric():
    manager = FakeIncidentManager()
    tool(manager).lookup(IncidentLookupInput(incident_id=12))
    assert TIMEOUT_SECONDS == 4.0
    assert manager.requests[0].extensions["timeout"] == {"connect": 4.0, "read": 4.0, "write": 4.0, "pool": 4.0}


@pytest.mark.parametrize("mode", ["timeout", "down", "500", "garbage"])
def test_failures_fall_back_to_unavailable_instead_of_raising(mode):
    out = tool(FakeIncidentManager(mode)).lookup(IncidentLookupInput(incident_id=12))
    assert out.status == "unavailable" and out.incidents == [] and out.error


def test_missing_ticket_is_not_found():
    assert tool(FakeIncidentManager()).lookup(IncidentLookupInput(incident_id=482)).status == "not_found"


def test_credentials_come_from_the_environment_never_from_code(monkeypatch):
    manager = FakeIncidentManager()
    monkeypatch.setenv("INCIDENTS_API_TOKEN", "token-from-env")
    tool(manager).lookup(IncidentLookupInput(incident_id=12))
    monkeypatch.delenv("INCIDENTS_API_TOKEN")
    tool(manager).lookup(IncidentLookupInput(incident_id=12))
    assert manager.requests[0].headers["Authorization"] == "Bearer token-from-env"
    assert "Authorization" not in manager.requests[1].headers          # the Incident Manager has no auth today


def test_input_contract_rejects_unknown_values():
    with pytest.raises(ValueError):
        IncidentLookupInput(status="closed")
    with pytest.raises(ValueError):
        IncidentLookupInput(incident_id=0)
    with pytest.raises(ValueError):
        IncidentLookupInput(incident_id=1, priority="high")


# ------------------------------------------------------------------ planner
@pytest.mark.parametrize("question, incident_query, rag_question", [
    ("¿En qué estado está el ticket 482?", {"incident_id": 482}, None),
    ("¿Cómo va el caso #12?", {"incident_id": 12}, None),
    ("¿Cuántas incidencias abiertas hay en Miami?", {"status": "open", "branch": "miami_office"}, None),
    ("¿Hay incidencias de SLA en curso?", {"status": "in_progress", "category": "sla_breach"}, None),
    ("¿En qué estado está la incidencia 12? ¿Y cuánto tarda de media una búsqueda ejecutiva?", {"incident_id": 12},
     "¿Y cuánto tarda de media una búsqueda ejecutiva?"),
    ("Revisa el ticket nº 15 y dime qué tarifa cobramos por headhunting", {"incident_id": 15}, "dime qué tarifa cobramos por headhunting"),
    ("¿Cuánto cuesta un programa de formación de 8 semanas?", None, "¿Cuánto cuesta un programa de formación de 8 semanas?"),
    ("¿Qué pasa en caso de que el candidato deje el puesto?", None, "¿Qué pasa en caso de que el candidato deje el puesto?"),
    ("¿Qué incluye el outsourcing y cuál es el tamaño mínimo?", None, "¿Qué incluye el outsourcing y cuál es el tamaño mínimo?"),
])
def test_planner_picks_the_sources_from_the_question(question, incident_query, rag_question):
    # every case asks something, so none is a statement (task 24: statements are memory candidates)
    assert plan_sources(question) == {"incident_query": incident_query, "rag_question": rag_question, "is_statement": False}


# ------------------------------------------------------------------ routing in the graph
class Rag:
    def __init__(self):
        self.questions = []

    def retrieve(self, question):
        self.questions.append(question)
        return [{"source_document": "hiring-process-sla", "section": "Tiempos", "chunk_index": 0, "text": "8 semanas", "score": 0.7}]

    def generate_answer(self, question, context):
        return "Una búsqueda ejecutiva tarda 8 semanas de media.\nFuente: hiring-process-sla · Tiempos"


def agent(tmp_path, manager):
    rag = Rag()
    return agent_pkg.Agent(retrieve=rag.retrieve, generate_answer=rag.generate_answer, no_context_answer="SIN INFO",
                           tracer=agent_pkg.JsonlTracer(tmp_path / "t.jsonl"), incidents_tool=tool(manager)), rag


def test_ticket_question_uses_the_tool_and_not_the_rag(tmp_path):
    a, rag = agent(tmp_path, FakeIncidentManager())
    run = a.run("¿En qué estado está la incidencia 12?")
    assert run.nodes == ["receive_question", "plan_sources", "incident_lookup", "respond"]
    assert run.sources == ["incident_lookup"] and rag.questions == []
    assert "está en curso" in run.answer and "#12" in run.answer


def test_knowledge_question_uses_the_rag_and_not_the_tool(tmp_path):
    manager = FakeIncidentManager()
    a, rag = agent(tmp_path, manager)
    run = a.run("¿Cuánto tarda una búsqueda ejecutiva?")
    assert run.sources == ["rag"] and manager.requests == []


def test_mixed_question_uses_the_tool_then_the_rag_for_its_own_part(tmp_path):
    a, rag = agent(tmp_path, FakeIncidentManager())
    run = a.run("¿En qué estado está la incidencia 12? ¿Y cuánto tarda de media una búsqueda ejecutiva?")
    assert run.sources == ["incident_lookup", "rag"]
    assert rag.questions == ["¿Y cuánto tarda de media una búsqueda ejecutiva?"]       # not the ticket clause
    assert run.answer.index("#12") < run.answer.index("8 semanas")


@pytest.mark.parametrize("mode", ["timeout", "down"])
def test_unavailable_incident_manager_gives_an_honest_answer(tmp_path, mode):
    a, _ = agent(tmp_path, FakeIncidentManager(mode))
    run = a.run("¿En qué estado está el ticket 12?")
    assert run.outcome == "answered" and "No pude confirmar el estado de la incidencia #12" in run.answer
    for status in ("abierta", "en curso", "resuelta", "descartada"):
        assert status not in run.answer
    event = [e for e in a.trace(run.trace_id) if e.get("node") == "incident_lookup"][0]
    assert event["output"]["incident_result"]["status"] == "unavailable"


def test_missing_ticket_is_reported_not_invented(tmp_path):
    a, _ = agent(tmp_path, FakeIncidentManager())
    run = a.run("¿En qué estado está el ticket 482?")
    assert run.answer.startswith("No encuentro la incidencia #482")


def test_filtered_answer_lists_the_real_rows():
    text = describe_incidents({"status": "open", "branch": "miami_office"},
                              {"status": "ok", "total_matches": 2, "incidents": TICKETS[:2]})
    assert text.splitlines()[0] == "Hay 2 incidencias en estado «abierta» de Oficina de Miami."
    assert "#14 «Queja por retraso en la terna»" in text and text.endswith("Fuente: gestor de incidencias")
