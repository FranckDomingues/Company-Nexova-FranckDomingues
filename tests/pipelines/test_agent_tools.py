"""Tasks 22–23 — the agent's incident tool (an MCP client since task 23), the source planner and the RAG/tool routing.

The tool loads its tools through a fake MCP layer (agent_fakes.FakeMcpServer: real LangChain tools with the
langchain-mcp-adapters output format and the server's JSON errors). The real server with OAuth is tested in
mcps/company-tools/tests; the end-to-end run is in docs/evidence/ai-eng-mcp-company-tools/. No network.

    python -m pytest tests/pipelines/test_agent_tools.py
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path

import pytest

pytest.importorskip("langgraph")
pytest.importorskip("langchain_mcp_adapters")

REPO = Path(__file__).resolve().parents[2]
if "nexova_agent" not in sys.modules:
    init = REPO / "services" / "agent" / "__init__.py"
    spec = importlib.util.spec_from_file_location("nexova_agent", init, submodule_search_locations=[str(init.parent)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
agent_pkg = sys.modules["nexova_agent"]
from agent_fakes import TICKETS, FakeMcpServer, mcp_tool  # noqa: E402
from nexova_agent.answers import describe_incidents  # noqa: E402
from nexova_agent.planner import plan_sources  # noqa: E402
from nexova_agent.tools import incidents as incidents_module  # noqa: E402
from nexova_agent.tools.incidents import (TIMEOUT_SECONDS, ClientCredentials, IncidentLookupInput,  # noqa: E402
                                          McpIncidentsTool, OAuthUnavailable)


# ------------------------------------------------------------------ tool contract (MCP client)
def test_lookup_by_id_calls_the_get_incident_mcp_tool():
    server = FakeMcpServer()
    out = mcp_tool(server).lookup(IncidentLookupInput(incident_id=12))
    assert out.status == "ok" and out.total_matches == 1 and out.via == "mcp:company-tools" and out.mcp_tool == "get_incident"
    assert out.incidents[0].status == "in_progress" and out.incidents[0].branch == "valencia_operations"
    assert server.calls == [("get_incident", {"incident_id": 12})]


def test_filters_go_to_list_incidents_with_the_api_values():
    server = FakeMcpServer()
    out = mcp_tool(server).lookup(IncidentLookupInput(status="open", branch="miami_office", limit=1))
    assert server.calls == [("list_incidents", {"status": "open", "branch": "miami_office", "limit": 1})]
    assert out.total_matches == 2 and [i.id for i in out.incidents] == [14]


def test_missing_ticket_is_not_found():
    out = mcp_tool(FakeMcpServer()).lookup(IncidentLookupInput(incident_id=482))
    assert out.status == "not_found" and out.mcp_tool == "get_incident"


@pytest.mark.parametrize("mode, error", [("down", "mcp unreachable"), ("unauthorized", "mcp unreachable: HTTPStatusError"),
                                         ("tool_error", "UPSTREAM_UNAVAILABLE"), ("garbage", "unexpected MCP response"),
                                         ("timeout", "timeout after 0.2 s")])
def test_failures_fall_back_to_unavailable_instead_of_raising(mode, error):
    out = mcp_tool(FakeMcpServer(mode), timeout=0.2).lookup(IncidentLookupInput(incident_id=12))
    assert out.status == "unavailable" and out.incidents == [] and error in out.error


def test_the_timeout_is_explicit_and_numeric():
    assert TIMEOUT_SECONDS == 6.0 and mcp_tool(FakeMcpServer()).timeout == 6.0


def _code_strings(source: str) -> str:
    """Names, attributes and string literals of a module, without its docstrings (which may describe the history)."""
    import ast
    tree = ast.parse(source)
    docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                  if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body
                  and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    parts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            parts.append(node.value)
        elif isinstance(node, ast.Name):
            parts.append(node.id)
        elif isinstance(node, ast.Attribute):
            parts.append(node.attr)
    return " ".join(parts)


def test_the_agent_has_no_direct_path_to_the_incident_manager():
    """Task 23: the task 22 HTTP tool is gone — the only way to the Incident Manager is the MCP server."""
    code = _code_strings(inspect.getsource(incidents_module))
    for direct in ("/api/incidents", "INCIDENTS_API_URL", "INCIDENTS_API_TOKEN", "Client"):
        assert direct not in code.split() and "/api/incidents" not in code, direct
    assert not hasattr(incidents_module, "IncidentsTool")
    for path in (REPO / "services" / "agent").rglob("*.py"):
        assert "/api/incidents" not in _code_strings(path.read_text(encoding="utf-8")), path


def test_the_agent_only_uses_read_tools():
    source = inspect.getsource(McpIncidentsTool)
    assert '"get_incident"' in source and '"list_incidents"' in source
    for write_tool in ("create_incident", "update_incident_status", "query_inventory"):
        assert write_tool not in source


def test_oauth_credentials_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("OAUTH_ISSUER", "http://kc.test/realms/nexova")
    monkeypatch.setenv("AGENT_OAUTH_CLIENT_SECRET", "secret-from-env")
    creds = ClientCredentials.from_env()
    assert creds.token_url == "http://kc.test/realms/nexova/protocol/openid-connect/token"
    assert creds.client_id == "nexova-agent" and creds._secret == "secret-from-env"
    monkeypatch.delenv("AGENT_OAUTH_CLIENT_SECRET")
    monkeypatch.delenv("KC_AGENT_CLIENT_SECRET", raising=False)
    with pytest.raises(OAuthUnavailable, match="not configured"):
        ClientCredentials.from_env().token()


def test_default_mcp_client_reuses_credentials_until_refresh(monkeypatch):
    from typing import get_type_hints

    assert get_type_hints(agent_pkg.Agent.__init__)["incidents_tool"] == McpIncidentsTool | None
    monkeypatch.setenv("AGENT_OAUTH_CLIENT_SECRET", "test-only")
    requests = []

    def issue(url, **kwargs):
        requests.append(url)
        return incidents_module.httpx.Response(200, json={"access_token": str(len(requests)), "expires_in": 90})

    monkeypatch.setattr(incidents_module.httpx, "post", issue)
    tool = McpIncidentsTool()
    assert tool.credentials.token() == tool.credentials.token() == "1"
    tool.credentials._expires_at = incidents_module.time.time() + 29
    assert tool.credentials.token() == "2"


def test_without_oauth_configuration_the_lookup_is_unavailable(monkeypatch):
    monkeypatch.delenv("AGENT_OAUTH_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("KC_AGENT_CLIENT_SECRET", raising=False)
    out = McpIncidentsTool(server_url="http://127.0.0.1:9/mcp").lookup(IncidentLookupInput(incident_id=12))
    assert out.status == "unavailable" and out.error.startswith("oauth:")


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
    return agent_pkg.Agent(harness=False, retrieve=rag.retrieve, generate_answer=rag.generate_answer, no_context_answer="SIN INFO",
                           tracer=agent_pkg.JsonlTracer(tmp_path / "t.jsonl"), incidents_tool=mcp_tool(manager)), rag


def test_ticket_question_uses_the_tool_and_not_the_rag(tmp_path):
    a, rag = agent(tmp_path, FakeMcpServer())
    run = a.run("¿En qué estado está la incidencia 12?")
    assert run.nodes == ["receive_question", "plan_sources", "incident_lookup", "respond"]
    assert run.sources == ["incident_lookup"] and rag.questions == []
    assert "está en curso" in run.answer and "#12" in run.answer


def test_knowledge_question_uses_the_rag_and_not_the_tool(tmp_path):
    manager = FakeMcpServer()
    a, rag = agent(tmp_path, manager)
    run = a.run("¿Cuánto tarda una búsqueda ejecutiva?")
    assert run.sources == ["rag"] and manager.calls == []


def test_mixed_question_uses_the_tool_then_the_rag_for_its_own_part(tmp_path):
    a, rag = agent(tmp_path, FakeMcpServer())
    run = a.run("¿En qué estado está la incidencia 12? ¿Y cuánto tarda de media una búsqueda ejecutiva?")
    assert run.sources == ["incident_lookup", "rag"]
    assert rag.questions == ["¿Y cuánto tarda de media una búsqueda ejecutiva?"]       # not the ticket clause
    assert run.answer.index("#12") < run.answer.index("8 semanas")


@pytest.mark.parametrize("mode", ["timeout", "down"])
def test_unavailable_incident_manager_gives_an_honest_answer(tmp_path, mode):
    a, _ = agent(tmp_path, FakeMcpServer(mode))
    run = a.run("¿En qué estado está el ticket 12?")
    assert run.outcome == "answered" and "No pude confirmar el estado de la incidencia #12" in run.answer
    for status in ("abierta", "en curso", "resuelta", "descartada"):
        assert status not in run.answer
    event = [e for e in a.trace(run.trace_id) if e.get("node") == "incident_lookup"][0]
    assert event["output"]["incident_result"]["status"] == "unavailable"


def test_missing_ticket_is_reported_not_invented(tmp_path):
    a, _ = agent(tmp_path, FakeMcpServer())
    run = a.run("¿En qué estado está el ticket 482?")
    assert run.answer.startswith("No encuentro la incidencia #482")


def test_filtered_answer_lists_the_real_rows():
    text = describe_incidents({"status": "open", "branch": "miami_office"},
                              {"status": "ok", "total_matches": 2, "incidents": TICKETS[:2]})
    assert text.splitlines()[0] == "Hay 2 incidencias en estado «abierta» de Oficina de Miami."
    assert "#14 «Queja por retraso en la terna»" in text and text.endswith("Fuente: gestor de incidencias")
