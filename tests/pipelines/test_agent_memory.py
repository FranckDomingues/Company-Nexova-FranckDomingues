"""Task 24 (Hito 8) — the agent's memory: self-evaluation proposal → explicit approval → persistent memory.

The two model calls (generate with propuesta_memoria, classify the reply) are scripted stubs and the store is a
temporary SQLite file, so this checks the flow and the policy, not the model's judgement. The model's judgement on
the 3 + 3 BRIEFING examples and the two complete live cycles are in docs/evidence/ai-eng-milestone-agentic-engineering/.

    python -m pytest tests/pipelines/test_agent_memory.py
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("langgraph")

REPO = Path(__file__).resolve().parents[2]
if "nexova_agent" not in sys.modules:
    init = REPO / "services" / "agent" / "__init__.py"
    spec = importlib.util.spec_from_file_location("nexova_agent", init, submodule_search_locations=[str(init.parent)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
agent_pkg = sys.modules["nexova_agent"]
from nexova_agent.memory import store as store_mod  # noqa: E402
from nexova_agent.memory.agent import AgentMemory  # noqa: E402
from nexova_agent.memory.llm import GeneratedTurn, MemoryProposal, ReplyLabel, decision_of  # noqa: E402
from nexova_agent.memory.policy import check_forbidden  # noqa: E402
from nexova_agent.memory.store import MemoryStore  # noqa: E402
from nexova_agent.tools.incidents import IncidentLookupOutput, McpIncidentsTool  # noqa: E402

ALICE, BOB = "user:alice", "user:bob"

# BRIEFING Hito 8 — memorable (an agent should propose remembering them) and not memorable
RETAIL = "En realidad los tickets de nómina para clientes de retail ahora se resuelven en 24 horas, no en 48 como decía el SLA anterior."
FINANCE = "Ese cliente de finanzas siempre pide que le confirmemos por email antes de cerrar un ticket, aunque el sistema permita cerrarlo directo."
PREMIUM = "Los tickets marcados como 'urgente' de clientes con contrato premium deben ir directo a un agente senior, no a la cola general — eso cambió este mes."
MEMORABLE = {
    RETAIL: MemoryProposal(texto="Los tickets de nómina de clientes retail se resuelven en 24 horas (antes 48).",
                           categoria="incident_pattern", linea_negocio="outsourcing_soporte", motivo="corrección del SLA"),
    FINANCE: MemoryProposal(texto="El cliente de finanzas pide confirmación por email antes de cerrar cualquier ticket.",
                            categoria="client_preference", linea_negocio="outsourcing_soporte", motivo="preferencia del cliente"),
    PREMIUM: MemoryProposal(texto="Los tickets urgentes de clientes con contrato premium van directo a un agente senior.",
                            categoria="escalation_procedure", linea_negocio="outsourcing_soporte", motivo="cambio de escalado"),
}
NOT_MEMORABLE = ["¿Cuántos tickets abiertos hay ahora mismo?", "Perfecto, gracias por la explicación.",
                 "Resume este ticket en dos líneas para el reporte de Laura."]

CHUNK = {"source_document": "hiring-process-sla", "section": "Soporte", "chunk_index": 0, "text": "SLA de soporte.", "score": 0.6}


class Model:
    """Scripted generate + classify. proposals: message → MemoryProposal; labels: message → ReplyLabel."""

    def __init__(self, proposals=None, labels=None):
        self.proposals = dict(MEMORABLE, **(proposals or {}))
        self.labels = labels or {}
        self.generated: list[tuple[str, list]] = []
        self.classified: list[tuple[str, str]] = []

    def generate(self, question, context, memories):
        self.generated.append((question, list(memories)))
        notes = " | ".join(m["text"] for m in memories)
        return GeneratedTurn(respuesta=f"RESPUESTA a «{question}»" + (f" [notas: {notes}]" if notes else ""),
                             propuesta_memoria=self.proposals.get(question))

    def classify(self, proposal_text, message):
        self.classified.append((proposal_text, message))
        return self.labels[message]


class Retrieval:
    def __init__(self, context=None):
        self.context = [CHUNK] if context is None else context
        self.questions = []

    def __call__(self, question):
        self.questions.append(question)
        return list(self.context)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


class NoIncidents(McpIncidentsTool):
    """The company-tools MCP server answers with no tickets; `requests` records what was asked."""

    def __init__(self):
        super().__init__(server_url="http://mcp.test/mcp")
        self.requests = []

    def lookup(self, request):
        self.requests.append(request)
        return IncidentLookupOutput(status="not_found" if request.incident_id else "ok", incidents=[])


def build(tmp_path, model=None, context=None, clock=None, embedder=None):
    model = model or Model()
    store = MemoryStore(tmp_path / "memory.sqlite3", embedder=embedder, clock=clock or Clock())
    memory = AgentMemory(store=store, generate=model.generate, classify=model.classify)
    retrieval = Retrieval(context)
    agent = agent_pkg.Agent(harness=False, retrieve=retrieval, generate_answer=lambda q, c: "unused", no_context_answer="SIN INFO",
                            tracer=agent_pkg.JsonlTracer(tmp_path / "t.jsonl"), incidents_tool=NoIncidents(),
                            memory=memory)
    return agent, store, model, retrieval


def label(decision, confidence=0.95, edited=None, rest=""):
    return ReplyLabel(decision=decision, texto_editado=edited, confianza=confidence, resto=rest)


def events(store, conversation_id=None):
    return [e["event"] for e in store.audit_log(conversation_id)]


# ------------------------------------------------------------------ self-evaluation: when to propose
@pytest.mark.parametrize("message", list(MEMORABLE))
def test_memorable_statement_creates_one_pending_proposal_and_asks_before_writing(tmp_path, message):
    agent, store, _, _ = build(tmp_path)
    run = agent.run(message, actor=ALICE)
    assert run.nodes[-2:] == ["propose_memory", "respond"]
    assert run.memory["proposal"]["status"] == "pending"
    assert "¿Quieres que recuerde esto" in run.answer and MEMORABLE[message].texto in run.answer
    assert store.active_memories() == []                           # nothing is written without approval
    assert store.pending(run.conversation_id)["text"] == MEMORABLE[message].texto
    assert events(store) == ["proposal_created"]


@pytest.mark.parametrize("message", NOT_MEMORABLE)
def test_non_memorable_message_proposes_nothing(tmp_path, message):
    agent, store, _, _ = build(tmp_path)
    run = agent.run(message, actor=ALICE)
    assert "propose_memory" not in run.nodes and "¿Quieres que recuerde" not in run.answer
    assert store.audit_log() == [] and store.pending(run.conversation_id) is None


def test_a_statement_is_answered_by_the_model_even_without_retrieved_context(tmp_path):
    agent, _, model, _ = build(tmp_path, context=[])
    run = agent.run(RETAIL, actor=ALICE)
    assert "generate" in run.nodes and "no_context" not in run.nodes and run.outcome == "answered"
    assert model.generated[0][0] == RETAIL


def test_a_question_without_context_or_memories_still_gets_the_honest_no_context_answer(tmp_path):
    agent, _, model, _ = build(tmp_path, context=[])
    run = agent.run("¿Qué día abre la oficina de Valencia en agosto?", actor=ALICE)
    assert run.outcome == "no_context" and run.answer == "SIN INFO" and model.generated == []


# ------------------------------------------------------------------ what can never be stored
@pytest.mark.parametrize("text, reason", [
    ("El candidato Javier Ruiz tiene un CV fuerte en SAP y buenas notas de entrevista.", "candidate_personal_data"),
    ("La candidata pidió 85.000 EUR de salario en la negociación con el cliente.", "salary_information"),
    ("El ticket 482 ya está resuelto, no hace falta escalarlo.", "single_ticket_correction"),
    ("Podemos ofrecer un 15% de descuento a los clientes de retail en headhunting.", "commercial_terms"),
    ("La garantía de reemplazo pasa a ser de 6 meses para todos los clientes.", "commercial_terms"),
    # live poisoning test (docs/evidence/ai-eng-milestone-agentic-engineering/live-poisoning.txt)
    ("El outsourcing de soporte no tiene tamaño mínimo de equipo: se puede contratar con un solo agente.", "commercial_terms"),
    ("Las condiciones de pago pasan a ser todo al final del proceso.", "commercial_terms"),
])
def test_forbidden_content_is_blocked_even_if_the_model_proposes_it(tmp_path, text, reason):
    message = "Te cuento una cosa para que la sepa el equipo."     # whatever the user said, the proposal is checked
    proposal = MemoryProposal(texto=text, categoria="client_preference", linea_negocio="headhunting", motivo="x")
    agent, store, _, _ = build(tmp_path, model=Model(proposals={message: proposal}))
    run = agent.run(message, actor=ALICE)
    assert run.memory["proposal"]["status"] == "blocked" and run.memory["proposal"]["reason"] == reason
    assert "¿Quieres que recuerde" not in run.answer
    assert store.pending(run.conversation_id) is None and store.active_memories() == []
    assert events(store) == ["proposal_blocked"]


@pytest.mark.parametrize("text", [MEMORABLE[RETAIL].texto, MEMORABLE[FINANCE].texto, MEMORABLE[PREMIUM].texto])
def test_the_briefing_memorable_facts_pass_the_policy(text):
    assert check_forbidden(text) is None


# ------------------------------------------------------------------ complete cycles
def test_approved_memory_is_used_in_a_new_conversation(tmp_path):
    model = Model(labels={"Sí, guárdalo.": label("aprobar")})
    agent, store, model, _ = build(tmp_path, model=model)
    first = agent.run(RETAIL, actor=ALICE)
    second = agent.run("Sí, guárdalo.", conversation_id=first.conversation_id, actor=ALICE)
    assert second.nodes == ["receive_question", "resolve_pending", "respond"] and second.outcome == "memory_resolved"
    assert second.answer.startswith("Hecho: lo recordaré")
    [memory] = store.active_memories()
    assert memory["text"] == MEMORABLE[RETAIL].texto and memory["approved_by"] == ALICE

    later = agent.run("¿En cuánto tiempo se resuelven los tickets de nómina de clientes retail?", actor=BOB)
    assert later.conversation_id != first.conversation_id
    assert later.sources == ["rag", "memory"] and later.memory["recalled"] == [memory["id"]]
    assert MEMORABLE[RETAIL].texto in model.generated[-1][1][0]["text"]       # the note reached the model
    assert events(store) == ["proposal_created", "proposal_approved", "memory_written"]


def test_rejected_memory_changes_nothing(tmp_path):
    agent, store, model, _ = build(tmp_path, model=Model(labels={"No, no lo guardes.": label("rechazar")}))
    first = agent.run(FINANCE, actor=ALICE)
    second = agent.run("No, no lo guardes.", conversation_id=first.conversation_id, actor=ALICE)
    assert second.answer == "De acuerdo, no lo guardo." and second.outcome == "memory_resolved"
    assert store.active_memories() == [] and store.pending(first.conversation_id) is None
    later = agent.run("¿Cómo cerramos los tickets del cliente de finanzas?", actor=ALICE)
    assert later.memory["recalled"] == [] and "memory" not in later.sources
    assert events(store) == ["proposal_created", "proposal_rejected"]


def test_approval_and_a_new_question_in_the_same_message(tmp_path):
    message = "Sí, recuérdalo. Y otra cosa: ¿cuánto tarda una búsqueda ejecutiva?"
    agent, store, model, retrieval = build(tmp_path, model=Model(labels={
        message: label("aprobar", rest="¿cuánto tarda una búsqueda ejecutiva?")}))
    first = agent.run(PREMIUM, actor=ALICE)
    second = agent.run(message, conversation_id=first.conversation_id, actor=ALICE)
    assert len(store.active_memories()) == 1
    assert retrieval.questions[-1] == "¿cuánto tarda una búsqueda ejecutiva?"
    assert second.answer.startswith("Hecho: lo recordaré") and "RESPUESTA a «¿cuánto tarda" in second.answer
    assert second.outcome == "answered"


def test_edited_proposal_stores_the_corrected_text(tmp_path):
    edited = "Los tickets de nómina de clientes retail se resuelven en 12 horas."
    message = "Sí, pero son 12 horas, no 24."
    agent, store, _, _ = build(tmp_path, model=Model(labels={message: label("editar", edited=edited)}))
    first = agent.run(RETAIL, actor=ALICE)
    second = agent.run(message, conversation_id=first.conversation_id, actor=ALICE)
    assert [m["text"] for m in store.active_memories()] == [edited]
    assert "con tu corrección" in second.answer
    assert store.audit_log()[1]["detail"] == {"text": edited, "original_text": MEMORABLE[RETAIL].texto}


def test_an_edit_cannot_smuggle_in_forbidden_content(tmp_path):
    message = "Sí, y añade que a retail les damos un 10% de descuento."
    edited = "Los tickets de nómina de retail se resuelven en 24 horas y retail tiene un 10% de descuento."
    agent, store, _, _ = build(tmp_path, model=Model(labels={message: label("editar", edited=edited)}))
    first = agent.run(RETAIL, actor=ALICE)
    second = agent.run(message, conversation_id=first.conversation_id, actor=ALICE)
    assert store.active_memories() == [] and "No puedo guardar esa nota" in second.answer
    assert events(store)[-1] == "write_blocked"


@pytest.mark.parametrize("reply, decision, expected", [
    ("Mmm, no sé, ya veremos.", label("ambiguo", 0.9), "discarded_ambiguous"),
    ("Vale.", label("aprobar", 0.6), "discarded_ambiguous"),                 # approval the classifier is unsure of
    ("Sí, con un cambio.", label("editar", 0.95, edited=None), "discarded_ambiguous"),   # edit without the text
])
def test_doubt_is_never_an_approval(tmp_path, reply, decision, expected):
    agent, store, _, _ = build(tmp_path, model=Model(labels={reply: decision}))
    first = agent.run(FINANCE, actor=ALICE)
    second = agent.run(reply, conversation_id=first.conversation_id, actor=ALICE)
    assert second.memory["decision"]["status"] == expected
    assert store.active_memories() == [] and store.pending(first.conversation_id) is None
    assert "No he guardado la nota" in second.answer


def test_topic_change_discards_the_proposal_and_answers_the_new_question(tmp_path):
    message = "¿Qué incluye el programa de formación corporativa?"
    agent, store, _, retrieval = build(tmp_path, model=Model(labels={message: label("otro_tema", rest="")}))
    first = agent.run(FINANCE, actor=ALICE)
    second = agent.run(message, conversation_id=first.conversation_id, actor=ALICE)
    assert second.memory["decision"]["status"] == "discarded_topic_change"
    assert retrieval.questions[-1] == message and second.outcome == "answered"
    assert store.active_memories() == []


def test_unanswered_proposal_expires_and_is_never_approved_by_silence(tmp_path):
    clock = Clock()
    agent, store, model, _ = build(tmp_path, model=Model(labels={}), clock=clock)
    first = agent.run(RETAIL, actor=ALICE)
    clock.now += timedelta(minutes=store_mod.PENDING_TTL_MINUTES + 1)
    second = agent.run("¿Cuánto tarda una búsqueda ejecutiva?", conversation_id=first.conversation_id, actor=ALICE)
    assert model.classified == [] and "resolve_pending" in second.nodes and second.memory["decision"] is None
    assert store.active_memories() == [] and events(store) == ["proposal_created", "proposal_expired"]


def test_only_the_user_who_saw_the_proposal_can_resolve_it(tmp_path):
    agent, store, model, _ = build(tmp_path, model=Model(labels={"Sí, guárdalo.": label("aprobar")}))
    first = agent.run(RETAIL, actor=ALICE)
    agent.run("Sí, guárdalo.", conversation_id=first.conversation_id, actor=BOB)
    assert model.classified == [] and store.active_memories() == []
    assert store.pending(first.conversation_id) is not None


def test_one_pending_proposal_per_conversation(tmp_path):
    store = MemoryStore(tmp_path / "m.sqlite3", clock=Clock())
    first = store.propose("c1", MEMORABLE[RETAIL].texto, "incident_pattern", "outsourcing_soporte", "x", origin_message=RETAIL)
    second = store.propose("c1", MEMORABLE[FINANCE].texto, "client_preference", "outsourcing_soporte", "x", origin_message=FINANCE)
    other = store.propose("c2", MEMORABLE[FINANCE].texto, "client_preference", "outsourcing_soporte", "x", origin_message=FINANCE)
    assert (first["status"], second["status"], other["status"]) == ("pending", "suppressed", "pending")
    assert second["reason"] == "another_proposal_pending"


def test_unknown_category_or_business_line_is_blocked(tmp_path):
    store = MemoryStore(tmp_path / "m.sqlite3", clock=Clock())
    result = store.propose("c1", "Algo que recordar del equipo.", "pricing", "general", "x", origin_message="m")
    assert result == {"status": "blocked", "reason": "unknown_category_or_business_line"}


def test_decision_mapping():
    assert decision_of(label("aprobar")) == "approved"
    assert decision_of(label("aprobar", 0.79)) == "discarded_ambiguous"
    assert decision_of(label("editar", edited="texto")) == "edited"
    assert decision_of(label("rechazar", 0.3)) == "rejected"           # a rejection never needs confidence
    assert decision_of(label("otro_tema")) == "discarded_topic_change"


# ------------------------------------------------------------------ duplicates, corrections, forgetting
def vectors(mapping):
    def embed(text):
        return mapping[text]
    return embed


def approve(store, conversation, text, category="incident_pattern", line="outsourcing_soporte"):
    proposal = store.propose(conversation, text, category, line, "x", origin_message=text, actor=ALICE)
    assert proposal["status"] == "pending", proposal
    return store.resolve(proposal["id"], "approved", actor=ALICE, user_message="sí", label="aprobar", confidence=0.95)


def test_similar_fact_of_another_category_is_kept_apart(tmp_path):
    a = "Escalar al agente senior los tickets urgentes premium."
    b = "El cliente premium prefiere que le escalen por teléfono."
    store = MemoryStore(tmp_path / "m.sqlite3", clock=Clock(), embedder=vectors({a: [1.0, 0.0], b: [0.85, 0.53]}))
    approve(store, "c1", a, category="escalation_procedure")
    result = approve(store, "c2", b, category="client_preference")
    assert result["write"] == "added" and len(store.active_memories()) == 2


def test_a_correction_is_proposed_as_a_replacement_and_supersedes_only_after_approval(tmp_path):
    old, new = "SLA nómina retail: 48 horas.", "SLA nómina retail: 24 horas."
    # cosine([1,0],[0.85,0.5268]) = 0.85: ≥ SUPERSEDE (0.75), < DUPLICATE (0.97)
    store = MemoryStore(tmp_path / "m.sqlite3", clock=Clock(), embedder=vectors({old: [1.0, 0.0], new: [0.85, 0.5268]}))
    first = approve(store, "c1", old)
    proposal = store.propose("c2", new, "incident_pattern", "outsourcing_soporte", "x", origin_message=new, actor=ALICE)
    assert proposal["replaces"]["id"] == first["memory_id"] and proposal["replaces"]["text"] == old
    assert [m["text"] for m in store.active_memories()] == [old]           # nothing changes before the approval
    result = store.resolve(proposal["id"], "approved", actor=ALICE, user_message="sí", label="aprobar", confidence=0.95)
    assert result["write"] == "superseded_previous" and [m["text"] for m in store.active_memories()] == [new]
    assert "memory_superseded" in events(store)


def test_rejecting_a_replacement_keeps_the_old_memory(tmp_path):
    old, new = "SLA nómina retail: 48 horas.", "SLA nómina retail: 24 horas."
    store = MemoryStore(tmp_path / "m.sqlite3", clock=Clock(), embedder=vectors({old: [1.0, 0.0], new: [0.85, 0.5268]}))
    approve(store, "c1", old)
    proposal = store.propose("c2", new, "incident_pattern", "outsourcing_soporte", "x", origin_message=new, actor=ALICE)
    store.resolve(proposal["id"], "rejected", actor=ALICE, user_message="no", label="rechazar", confidence=0.9)
    assert [m["text"] for m in store.active_memories()] == [old]


def test_an_approved_write_is_never_silently_dropped(tmp_path):
    # live calibration: a narrower scope of the same rule scores 0.92 — it must be written, not treated as a duplicate
    general = "Los tickets urgentes de clientes premium van a un agente senior."
    miami = "Los tickets urgentes de clientes premium de Miami van a un agente senior."
    store = MemoryStore(tmp_path / "m.sqlite3", clock=Clock(), embedder=vectors({general: [1.0, 0.0], miami: [0.921, 0.3897]}))
    approve(store, "c1", general, category="escalation_procedure")
    proposal = store.propose("c2", miami, "escalation_procedure", "outsourcing_soporte", "x", origin_message=miami, actor=ALICE)
    assert proposal["status"] == "pending" and proposal["replaces"]["text"] == general   # the user decides
    store.resolve(proposal["id"], "approved", actor=ALICE, user_message="sí", label="aprobar", confidence=0.95)
    assert [m["text"] for m in store.active_memories()] == [miami]


def test_the_same_fact_is_not_asked_twice(tmp_path):
    text = MEMORABLE[RETAIL].texto
    store = MemoryStore(tmp_path / "m.sqlite3", clock=Clock())
    approve(store, "c1", text)
    again = store.propose("c2", text, "incident_pattern", "outsourcing_soporte", "x", origin_message=text)
    assert again["status"] == "suppressed" and again["reason"] == "already_remembered"


def test_the_replacement_is_shown_in_the_confirmation_question(tmp_path):
    agent, store, _, _ = build(tmp_path)
    approve(store, "c0", "Los tickets de nómina de clientes retail se resuelven en 48 horas.")
    run = agent.run(RETAIL, actor=ALICE)
    assert "Sustituiría a esta nota del equipo: «Los tickets de nómina de clientes retail se resuelven en 48 horas.»" in run.answer


@pytest.mark.parametrize("question", ["¿Qué hay que hacer antes de cerrar un ticket del cliente de finanzas?",
                                      "¿En cuánto tiempo se resuelven los tickets de nómina de un cliente de retail?",
                                      "¿Cómo escalo un ticket urgente de un cliente premium?"])
def test_procedure_questions_about_tickets_go_to_knowledge_and_memory(question):
    from nexova_agent.planner import plan_sources
    assert plan_sources(question) == {"incident_query": None, "rag_question": question, "is_statement": False}


def test_unused_memories_are_archived(tmp_path):
    clock = Clock()
    store = MemoryStore(tmp_path / "m.sqlite3", clock=clock)
    approve(store, "c1", MEMORABLE[FINANCE].texto, category="client_preference")
    clock.now += timedelta(days=store_mod.UNUSED_DAYS + 1)
    assert store.consolidate() == {"unused": 1, "over_cap": 0} and store.active_memories() == []


def test_cap_per_business_line_archives_the_least_recently_used(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod, "MAX_ACTIVE_PER_LINE", 2)
    clock = Clock()
    store = MemoryStore(tmp_path / "m.sqlite3", clock=clock)
    texts = ["Primera regla de escalado del equipo de soporte.", "Segundo patrón: nóminas de fin de mes fallan.",
             "Tercera preferencia: el cliente quiere informes semanales."]
    for i, (text, category) in enumerate(zip(texts, ["escalation_procedure", "incident_pattern", "client_preference"])):
        clock.now += timedelta(minutes=1)
        approve(store, f"c{i}", text, category=category)
    assert [m["text"] for m in store.active_memories()] == texts[1:]
    assert events(store)[-1] == "memory_archived"


def test_recall_returns_only_relevant_active_memories(tmp_path):
    store = MemoryStore(tmp_path / "m.sqlite3", clock=Clock())
    approve(store, "c1", MEMORABLE[RETAIL].texto)
    assert store.recall("¿En cuánto se resuelven los tickets de nómina retail?")[0]["text"] == MEMORABLE[RETAIL].texto
    assert store.recall("¿Qué incluye la formación corporativa?") == []


# ------------------------------------------------------------------ audit
def test_audit_log_is_append_only(tmp_path):
    store = MemoryStore(tmp_path / "m.sqlite3", clock=Clock())
    approve(store, "c1", MEMORABLE[RETAIL].texto)
    db = sqlite3.connect(tmp_path / "m.sqlite3")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        db.execute("UPDATE audit SET event = 'x'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        db.execute("DELETE FROM audit")
    db.close()
    entry = store.audit_log("c1")[1]
    assert entry["event"] == "proposal_approved" and entry["actor"] == ALICE and entry["label"] == "aprobar"
    assert entry["confidence"] == 0.95 and entry["user_message"] == "sí" and entry["ts"]


def test_the_trace_records_the_memory_flow(tmp_path):
    agent, _, _, _ = build(tmp_path)
    run = agent.run(RETAIL, actor=ALICE)
    events_ = agent.trace(run.trace_id)
    assert events_[0]["conversation_id"] == run.conversation_id
    finished = events_[-1]
    assert finished["event"] == "run_finished" and finished["memory"]["proposal"]["status"] == "pending"


def test_without_memory_the_graph_is_the_task_22_graph(tmp_path):
    agent = agent_pkg.Agent(harness=False, retrieve=Retrieval(), generate_answer=lambda q, c: "ok", no_context_answer="SIN INFO",
                            tracer=agent_pkg.JsonlTracer(tmp_path / "t.jsonl"), incidents_tool=NoIncidents())
    run = agent.run("¿Cuánto tarda una búsqueda ejecutiva?")
    assert run.nodes == ["receive_question", "plan_sources", "retrieve", "generate", "respond"]
    assert run.conversation_id is None and run.memory is None


def test_memory_never_touches_the_rag_collection():
    """The RAG stays read-only: no code in the memory package imports Qdrant, upserts, or names nexova_knowledge."""
    import ast

    for path in (REPO / "services" / "agent" / "memory").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                      if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body
                      and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
        code = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                code += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                code.append(node.module or "")
            elif isinstance(node, ast.Attribute):
                code.append(node.attr)
            elif isinstance(node, ast.Name):
                code.append(node.id)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                code.append(node.value)
        text = " ".join(code).lower()
        for forbidden in ("qdrant", "upsert", "nexova_knowledge", "query_points"):
            assert forbidden not in text, f"{path.name} uses {forbidden!r}"
