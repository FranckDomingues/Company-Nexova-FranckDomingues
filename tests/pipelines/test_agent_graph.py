"""Tasks 21–22 — unit tests of the LangGraph agent (services/agent/): structure, routing, node contract,
compile-time failures, checkpointing and the JSONL trace. Stubs only: no Qdrant, no LLM, no network (the incident
tool gets an httpx.MockTransport; its own tests are in test_agent_tools.py).

    python -m pytest tests/pipelines/test_agent_graph.py
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

pytest.importorskip("langgraph")
import httpx  # noqa: E402
from langgraph.graph import END, START, StateGraph  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def _load_agent():
    if "nexova_agent" in sys.modules:
        return sys.modules["nexova_agent"]
    init = REPO / "services" / "agent" / "__init__.py"
    spec = importlib.util.spec_from_file_location("nexova_agent", init, submodule_search_locations=[str(init.parent)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


agent_pkg = _load_agent()
from nexova_agent import graph as graph_mod, nodes, runner, tracing  # noqa: E402
from nexova_agent.pipeline import rag_pipeline  # noqa: E402
from nexova_agent.tools.incidents import IncidentsTool  # noqa: E402

TICKET = {"id": 12, "title": "Candidato no se presentó a la entrevista final", "description": "…", "category": "candidate_issue",
          "status": "in_progress", "origin": "customer", "branch": "miami_office",
          "created_at": "2026-12-10T09:00:00Z", "updated_at": "2026-12-12T16:30:00Z"}


def incidents_tool(handler=None):
    def default(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/incidents/12":
            return httpx.Response(200, json=TICKET)
        return httpx.Response(404, json={"detail": "Incident not found."})
    return IncidentsTool(base_url="http://incidents.test", transport=httpx.MockTransport(handler or default))

CHUNK = {"company": "nexova", "source_document": "pricing-model", "section": "Formación corporativa", "language": "es",
         "chunk_index": 2, "text": "Programa de 8 semanas: desde 6.200 USD para grupos de hasta 15 personas.", "score": 0.667}


class Spy:
    def __init__(self, context=None, answer="Desde 6.200 USD.\nFuente: pricing-model · Formación corporativa", fail=False):
        self.context = [CHUNK] if context is None else context
        self.answer, self.fail = answer, fail
        self.retrieved: list[str] = []
        self.generated: list[tuple[str, list]] = []

    def retrieve(self, question):
        self.retrieved.append(question)
        return list(self.context)

    def generate_answer(self, question, context):
        self.generated.append((question, context))
        if self.fail:
            raise RuntimeError("LLM unreachable: secret-host.example:443")
        return self.answer


def make_agent(tmp_path, spy, **kwargs):
    kwargs.setdefault("incidents_tool", incidents_tool())
    return agent_pkg.Agent(retrieve=spy.retrieve, generate_answer=spy.generate_answer, no_context_answer="SIN INFO",
                           tracer=agent_pkg.JsonlTracer(tmp_path / "t.jsonl"), **kwargs)


# ------------------------------------------------------------------ structure
def test_graph_has_single_responsibility_nodes_and_conditional_exits(tmp_path):
    drawn = make_agent(tmp_path, Spy()).graph.get_graph()
    assert set(drawn.nodes) - {START, END} == {"receive_question", "plan_sources", "incident_lookup", "retrieve",
                                               "no_context", "generate", "respond"}
    edges = {(e.source, e.target): e.conditional for e in drawn.edges}
    assert edges[("receive_question", "plan_sources")] and edges[("receive_question", END)]
    assert edges[("plan_sources", "incident_lookup")] and edges[("plan_sources", "retrieve")]
    assert edges[("incident_lookup", "retrieve")] and edges[("incident_lookup", "respond")]
    assert edges[("retrieve", "generate")] and edges[("retrieve", "no_context")]
    assert not any(target == "generate" for (source, target) in edges if source != "retrieve")   # never generate without retrieving


def test_state_is_minimal_with_no_conversation_history():
    # task 24 adds the conversation keys of the memory flow; still no message history in the state
    assert set(agent_pkg.AgentState.__annotations__) == {"question", "incident_query", "rag_question", "incident_result",
                                                          "context", "rag_answer", "answer", "outcome", "is_statement",
                                                          "trace_id", "conversation_id", "actor", "memory_decision",
                                                          "memories", "memory_proposal"}
    assert not any("history" in key or "messages" in key for key in agent_pkg.AgentState.__annotations__)


def test_unknown_edge_fails_at_compile_time_with_a_clear_error():
    builder = StateGraph(agent_pkg.AgentState)
    builder.add_node("receive_question", nodes.receive_question)
    builder.add_edge(START, "receive_question")
    builder.add_edge("receive_question", "retrieve")             # node never added
    with pytest.raises(agent_pkg.AgentGraphError, match="unknown node `retrieve`"):
        agent_pkg.compile_agent_graph(builder)


def test_orphan_node_fails_at_compile_time():
    spy = Spy()
    builder = agent_pkg.build_graph(spy.retrieve, spy.generate_answer, "SIN INFO", incidents_tool())
    builder.add_node("escalate_to_human", lambda state: {})      # not connected: LangGraph alone would accept it
    with pytest.raises(agent_pkg.AgentGraphError, match="not reachable from START: escalate_to_human"):
        agent_pkg.compile_agent_graph(builder)


def test_node_writing_outside_the_state_fails_instead_of_being_dropped(tmp_path):
    tracer = agent_pkg.JsonlTracer(tmp_path / "t.jsonl")
    builder = StateGraph(agent_pkg.AgentState)
    builder.add_node("receive_question", tracer.wrap("receive_question", lambda state: {"history": []}))
    builder.add_edge(START, "receive_question")
    builder.add_edge("receive_question", END)
    compiled = agent_pkg.compile_agent_graph(builder)
    with pytest.raises(tracing.AgentStateError, match="history"):
        compiled.invoke({"question": "hola"}, {"configurable": {"thread_id": "x"}})


# ------------------------------------------------------------------ routing and node contract
def test_answered_run_retrieves_once_then_generates_from_that_context(tmp_path):
    spy = Spy()
    run = make_agent(tmp_path, spy).run("  ¿Cuánto cuesta   un programa de 8 semanas?  ")
    assert run.nodes == ["receive_question", "plan_sources", "retrieve", "generate", "respond"]
    assert run.sources == ["rag"]
    assert run.outcome == "answered" and run.answer == spy.answer
    assert spy.retrieved == ["¿Cuánto cuesta un programa de 8 semanas?"]
    assert spy.generated == [("¿Cuánto cuesta un programa de 8 semanas?", [CHUNK])]   # the context retrieve produced


def test_no_context_routes_to_the_honest_answer_without_generating(tmp_path):
    spy = Spy(context=[])
    run = make_agent(tmp_path, spy).run("¿Cuál es la capital de Francia?")
    assert run.nodes == ["receive_question", "plan_sources", "retrieve", "no_context", "respond"]
    assert (run.outcome, run.answer) == ("no_context", "SIN INFO")
    assert spy.generated == []


@pytest.mark.parametrize("question", ["", "   ", "ok", "x" * 1001])
def test_invalid_question_ends_before_retrieving(tmp_path, question):
    spy = Spy()
    run = make_agent(tmp_path, spy).run(question)
    assert run.nodes == ["receive_question"] and run.outcome == "invalid_question" and run.sources == []
    assert spy.retrieved == [] and spy.generated == []


def test_default_agent_reuses_data_pipelines_rag_and_never_calls_query(tmp_path, monkeypatch):
    rag = rag_pipeline()
    spy = Spy()
    monkeypatch.setattr(rag, "retrieve", spy.retrieve)
    monkeypatch.setattr(rag, "generate_answer", spy.generate_answer)
    monkeypatch.setattr(rag, "query", lambda *a, **k: pytest.fail("the monolithic query() must not be called"))
    agent = agent_pkg.Agent(tracer=agent_pkg.JsonlTracer(tmp_path / "t.jsonl"), incidents_tool=incidents_tool())
    run = agent.run("¿Cuánto cuesta un programa de 8 semanas?")
    assert run.outcome == "answered" and len(spy.retrieved) == 1 and len(spy.generated) == 1
    monkeypatch.setattr(spy, "context", [])
    assert agent.run("¿Capital de Francia?").answer == rag.NO_CONTEXT_ANSWER   # the RAG's own honest answer


# ------------------------------------------------------------------ checkpointing
def test_every_transition_is_checkpointed_and_the_run_can_be_inspected(tmp_path):
    agent = make_agent(tmp_path, Spy())
    run = agent.run("¿Cuánto cuesta un programa de 8 semanas?")
    history = list(reversed(agent.checkpoints(run.trace_id)))     # oldest first
    assert [tuple(c["next"]) for c in history] == [("__start__",), ("receive_question",), ("plan_sources",), ("retrieve",),
                                                   ("generate",), ("respond",), ()]
    assert history[-1]["state_keys"] == ["answer", "context", "incident_query", "is_statement", "outcome", "question",
                                         "rag_answer", "rag_question"]
    final = agent.graph.get_state({"configurable": {"thread_id": run.trace_id}})
    assert final.values["answer"] == run.answer


def test_a_run_can_be_resumed_from_a_checkpoint(tmp_path):
    spy = Spy()
    agent = make_agent(tmp_path, spy)
    run = agent.run("¿Cuánto cuesta un programa de 8 semanas?")
    config = {"configurable": {"thread_id": run.trace_id}}
    before_generate = next(s for s in agent.graph.get_state_history(config) if s.next == ("generate",))
    resumed = agent.graph.invoke(None, before_generate.config)    # replays only the generate step
    assert resumed["answer"] == spy.answer
    assert len(spy.retrieved) == 1 and len(spy.generated) == 2


def test_checkpoints_of_old_runs_are_released(tmp_path):
    agent = make_agent(tmp_path, Spy(), max_threads=2)
    ids = [agent.run(f"¿Pregunta número {i}?").trace_id for i in range(3)]
    assert agent.checkpoints(ids[0]) == []
    assert agent.checkpoints(ids[2])


# ------------------------------------------------------------------ trace
def test_each_run_writes_a_queryable_trace(tmp_path):
    agent = make_agent(tmp_path, Spy())
    run = agent.run("¿Cuánto cuesta un programa de 8 semanas?")
    other = agent.run("   ")
    events = agent.trace(run.trace_id)
    assert [e["event"] for e in events] == ["run_started"] + ["node"] * 5 + ["run_finished"]
    assert [(e["node"], e["order"], e["source"]) for e in events if e["event"] == "node"] == [
        ("receive_question", 1, None), ("plan_sources", 2, None), ("retrieve", 3, "rag"), ("generate", 4, None), ("respond", 5, None)]
    retrieve = events[3]
    assert retrieve["output"]["context"] == [{"source_document": "pricing-model", "section": "Formación corporativa", "chunk_index": 2, "score": 0.667}]
    assert "text" not in retrieve["output"]["context"][0]
    assert events[-1]["answer"] == run.answer and events[-1]["nodes"] == run.nodes and events[-1]["sources"] == ["rag"]
    assert all(e["trace_id"] == other.trace_id for e in agent.trace(other.trace_id))


def test_a_failing_node_is_recorded_in_the_trace(tmp_path):
    agent = make_agent(tmp_path, Spy(fail=True))
    with pytest.raises(runner.AgentRunFailed) as failure:
        agent.run("¿Cuánto cuesta un programa de 8 semanas?")
    assert failure.value.node == "generate"
    events = agent.trace(failure.value.trace_id)
    assert events[-2]["status"] == "error" and events[-2]["error"].startswith("RuntimeError")
    assert events[-1]["event"] == "run_failed" and events[-1]["failed_node"] == "generate"
