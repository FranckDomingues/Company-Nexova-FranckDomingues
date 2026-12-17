"""Graph nodes, one responsibility each, and the routing functions of the conditional edges.

Node contract: `retrieve` calls retrieve() and `generate` calls generate_answer(question, context) with the context
`retrieve` already produced — no node calls the monolithic query(). `incident_lookup` only calls the incident tool.

Memory nodes (task 24, only in a graph built with an AgentMemory):
  resolve_pending  the conversation has a pending proposal → classify this message against it and resolve it
                   (approve / edit / reject / discard). Silence, doubt or a topic change never approve.
  recall_memory    read the approved memories relevant to the question (read-only).
  generate         with memory: ONE structured call → answer + propuesta_memoria (memory/llm.py).
  propose_memory   hand the proposal to the store, which applies the policy (forbidden content, one pending at a
                   time, already remembered); nothing is written to memory here.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from pydantic import ValidationError

from .answers import describe_incidents
from .memory.agent import AgentMemory
from .memory.llm import decision_of
from .planner import plan_sources as _plan
from .state import AgentState
from .tools.incidents import IncidentLookupInput, IncidentLookupOutput, McpIncidentsTool

QUESTION_MIN = 3
QUESTION_MAX = 1000
INVALID_QUESTION_ANSWER = (
    f"La pregunta está vacía o no tiene entre {QUESTION_MIN} y {QUESTION_MAX} caracteres. "
    "Escribe qué quieres saber sobre las líneas de servicio, precios, plazos u objeciones de Nexova, "
    "o sobre el estado de un ticket."
)

Retrieve = Callable[[str], list[dict[str, Any]]]
GenerateAnswer = Callable[[str, list[dict[str, Any]]], str]


def receive_question(state: AgentState) -> AgentState:
    """Normalize the question and decide whether it can be answered at all (no tool, no retrieval, no model)."""
    question = re.sub(r"\s+", " ", state.get("question") or "").strip()
    if not QUESTION_MIN <= len(question) <= QUESTION_MAX:
        return {"question": question, "outcome": "invalid_question", "answer": INVALID_QUESTION_ANSWER}
    return {"question": question}


def plan_sources(state: AgentState) -> AgentState:
    """Decide the sources from the question: the incident tool, the RAG, or both (planner.py)."""
    return _plan(state["question"])


def make_incident_node(tool: McpIncidentsTool) -> Callable[[AgentState], AgentState]:
    def incident_lookup(state: AgentState) -> AgentState:
        try:
            request = IncidentLookupInput.model_validate(state["incident_query"])
        except ValidationError as exc:
            result = IncidentLookupOutput(status="unavailable", error=f"invalid tool input: {str(exc)[:200]}")
        else:
            result = tool.lookup(request)
        return {"incident_result": result.model_dump(mode="json")}
    return incident_lookup


def make_retrieve_node(retrieve: Retrieve) -> Callable[[AgentState], AgentState]:
    def retrieve_node(state: AgentState) -> AgentState:
        return {"context": retrieve(state["rag_question"])}
    return retrieve_node


def make_no_context_node(no_context_answer: str) -> Callable[[AgentState], AgentState]:
    def no_context(state: AgentState) -> AgentState:
        """Nothing above min_score: say so honestly instead of generating over an empty context."""
        return {"rag_answer": no_context_answer}
    return no_context


def make_generate_node(generate_answer: GenerateAnswer) -> Callable[[AgentState], AgentState]:
    def generate(state: AgentState) -> AgentState:
        return {"rag_answer": generate_answer(state["rag_question"], state["context"])}
    return generate


def respond(state: AgentState) -> AgentState:
    """Final answer: memory acknowledgement (if any), the tool part, the knowledge-base part, the memory question."""
    parts = []
    acknowledgement = memory_acknowledgement(state.get("memory_decision"))
    if acknowledgement:
        parts.append(acknowledgement)
    if state.get("incident_result") is not None:
        parts.append(describe_incidents(state["incident_query"], state["incident_result"]))
    if state.get("rag_answer"):
        parts.append(state["rag_answer"])
    proposal = state.get("memory_proposal") or {}
    if proposal.get("status") == "pending":
        parts.append(memory_question(proposal["texto"], (proposal.get("replaces") or {}).get("text")))
    if state.get("incident_result") is None and not state.get("rag_answer"):
        outcome = "memory_resolved"                  # the message only answered the pending proposal
    elif state.get("incident_result") is None and not state.get("context") and not state.get("memories") \
            and not state.get("is_statement"):
        outcome = "no_context"
    else:
        outcome = "answered"
    return {"answer": "\n\n".join(parts), "outcome": outcome}


# ---------------------------------------------------------------- memory (task 24)
MEMORY_ACKNOWLEDGEMENTS = {
    "approved": "Hecho: lo recordaré en próximas conversaciones — «{text}».",
    "edited": "Hecho: lo recordaré con tu corrección — «{text}».",
    "rejected": "De acuerdo, no lo guardo.",
    "discarded_ambiguous": "No he guardado la nota propuesta: no había una aprobación clara. Si quieres que la recuerde, "
                           "vuelve a contármelo.",
    "discarded_topic_change": "He descartado la nota que te propuse antes (no la guardo).",
    "blocked": "No puedo guardar esa nota: {reason_text}.",
}
BLOCK_REASONS = {
    "candidate_personal_data": "contiene datos personales de un candidato",
    "salary_information": "contiene información salarial de una negociación",
    "single_ticket_correction": "es una corrección de un ticket concreto, no una regla general",
    "commercial_terms": "las tarifas, descuentos y garantías solo los cambia la documentación oficial",
}


def memory_acknowledgement(decision: dict[str, Any] | None) -> str | None:
    if not decision:
        return None
    template = MEMORY_ACKNOWLEDGEMENTS.get(decision.get("status", ""))
    if template is None:
        return None
    return template.format(text=decision.get("text", ""),
                           reason_text=BLOCK_REASONS.get(decision.get("reason", ""), "no cumple la política de memoria"))


def memory_question(text: str, replaces: str | None = None) -> str:
    replacing = f" Sustituiría a esta nota del equipo: «{replaces}»." if replaces else ""
    return (f"¿Quieres que recuerde esto para próximas conversaciones del equipo? «{text}»{replacing} "
            "Responde sí, no, o corrígelo.")


def make_resolve_pending_node(memory: AgentMemory) -> Callable[[AgentState], AgentState]:
    def resolve_pending(state: AgentState) -> AgentState:
        conversation_id = state.get("conversation_id")
        pending = memory.store.pending(conversation_id) if conversation_id else None
        if pending is None or pending.get("proposed_by_actor") != state.get("actor"):
            return {}                                 # nothing to resolve: the message is a normal question
        label = memory.classify(pending["text"], state["question"])
        decision = decision_of(label)
        result = memory.store.resolve(pending["id"], decision, actor=state.get("actor"), user_message=state["question"],
                                      label=label.decision, confidence=label.confianza, edited_text=label.texto_editado)
        remainder = state["question"] if decision == "discarded_topic_change" else label.resto
        remainder = re.sub(r"\s+", " ", remainder or "").strip()
        update: AgentState = {"memory_decision": {**result, "label": label.decision, "confidence": label.confianza}}
        update["question"] = remainder if len(remainder) >= QUESTION_MIN else ""
        return update
    return resolve_pending


def make_recall_node(memory: AgentMemory) -> Callable[[AgentState], AgentState]:
    def recall_memory(state: AgentState) -> AgentState:
        return {"memories": memory.store.recall(state.get("rag_question") or state["question"])}
    return recall_memory


def make_memory_generate_node(memory: AgentMemory) -> Callable[[AgentState], AgentState]:
    def generate(state: AgentState) -> AgentState:
        turn = memory.generate(state["rag_question"], state.get("context") or [], state.get("memories") or [])
        proposal = turn.propuesta_memoria.model_dump() if turn.propuesta_memoria else None
        return {"rag_answer": turn.respuesta, "memory_proposal": proposal}
    return generate


def make_propose_node(memory: AgentMemory) -> Callable[[AgentState], AgentState]:
    def propose_memory(state: AgentState) -> AgentState:
        proposal = dict(state["memory_proposal"])
        if not state.get("conversation_id"):
            return {"memory_proposal": {**proposal, "status": "skipped", "reason": "no_conversation"}}
        result = memory.store.propose(state["conversation_id"], proposal["texto"], proposal["categoria"],
                                      proposal["linea_negocio"], proposal["motivo"], origin_message=state["question"],
                                      actor=state.get("actor"), trace_id=state.get("trace_id"))
        return {"memory_proposal": {**proposal, "status": result["status"], "reason": result.get("reason"),
                                    "proposal_id": result.get("id"), "replaces": result.get("replaces")}}
    return propose_memory


# ---------------------------------------------------------------- exit conditions (conditional edges)
def after_receive(state: AgentState) -> str:
    return "rejected" if state.get("outcome") in ("invalid_question", "guard_blocked", "guard_redirected") else "valid"


def after_plan(state: AgentState) -> str:
    return "incidents" if state.get("incident_query") is not None else "knowledge"


def after_incidents(state: AgentState) -> str:
    return "knowledge" if state.get("rag_question") else "respond"


def after_retrieve(state: AgentState) -> str:
    return "has_context" if state.get("context") else "no_context"


def after_resolve(state: AgentState) -> str:
    return "continue" if state.get("question") else "done"


def after_recall(state: AgentState) -> str:
    """With memory, the model also answers when only a memory matched or when the user is informing/correcting."""
    return "generate" if state.get("context") or state.get("memories") or state.get("is_statement") else "no_context"


def after_generate(state: AgentState) -> str:
    return "propose" if state.get("memory_proposal") else "respond"
