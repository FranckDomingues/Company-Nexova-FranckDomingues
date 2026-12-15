"""Graph nodes, one responsibility each, and the routing functions of the conditional edges.

Node contract: `retrieve` calls retrieve() and `generate` calls generate_answer(question, context) with the context
`retrieve` already produced — no node calls the monolithic query(). `incident_lookup` only calls the incident tool.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from pydantic import ValidationError

from .answers import describe_incidents
from .planner import plan_sources as _plan
from .state import AgentState
from .tools.incidents import IncidentLookupInput, IncidentLookupOutput, IncidentsTool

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


def make_incident_node(tool: IncidentsTool) -> Callable[[AgentState], AgentState]:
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
    """Final answer: the tool part (if any) then the knowledge-base part (if any)."""
    parts = []
    if state.get("incident_result") is not None:
        parts.append(describe_incidents(state["incident_query"], state["incident_result"]))
    if state.get("rag_answer"):
        parts.append(state["rag_answer"])
    no_context = state.get("incident_result") is None and not state.get("context")
    return {"answer": "\n\n".join(parts), "outcome": "no_context" if no_context else "answered"}


# ---------------------------------------------------------------- exit conditions (conditional edges)
def after_receive(state: AgentState) -> str:
    return "rejected" if state.get("outcome") == "invalid_question" else "valid"


def after_plan(state: AgentState) -> str:
    return "incidents" if state.get("incident_query") is not None else "knowledge"


def after_incidents(state: AgentState) -> str:
    return "knowledge" if state.get("rag_question") else "respond"


def after_retrieve(state: AgentState) -> str:
    return "has_context" if state.get("context") else "no_context"
