"""Graph nodes, one responsibility each, and the routing functions of the conditional edges.

Node contract (statement): `retrieve` calls retrieve() and `generate` calls generate_answer(question, context)
with the context `retrieve` already produced. No node calls the monolithic query() — that would retrieve twice.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from .state import AgentState

QUESTION_MIN = 3
QUESTION_MAX = 1000
INVALID_QUESTION_ANSWER = (
    f"La pregunta está vacía o no tiene entre {QUESTION_MIN} y {QUESTION_MAX} caracteres. "
    "Escribe qué quieres saber sobre las líneas de servicio, precios, plazos u objeciones de Nexova."
)

Retrieve = Callable[[str], list[dict[str, Any]]]
GenerateAnswer = Callable[[str, list[dict[str, Any]]], str]


def receive_question(state: AgentState) -> AgentState:
    """Normalize the question and decide whether it can be answered at all (no retrieval, no model)."""
    question = re.sub(r"\s+", " ", state.get("question") or "").strip()
    if not QUESTION_MIN <= len(question) <= QUESTION_MAX:
        return {"question": question, "outcome": "invalid_question", "answer": INVALID_QUESTION_ANSWER}
    return {"question": question}


def make_retrieve_node(retrieve: Retrieve) -> Callable[[AgentState], AgentState]:
    def retrieve_node(state: AgentState) -> AgentState:
        return {"context": retrieve(state["question"])}
    return retrieve_node


def make_no_context_node(no_context_answer: str) -> Callable[[AgentState], AgentState]:
    def no_context(state: AgentState) -> AgentState:
        """Nothing above min_score: say so honestly instead of generating over an empty context."""
        return {"answer": no_context_answer, "outcome": "no_context"}
    return no_context


def make_generate_node(generate_answer: GenerateAnswer) -> Callable[[AgentState], AgentState]:
    def generate(state: AgentState) -> AgentState:
        return {"answer": generate_answer(state["question"], state["context"]), "outcome": "answered"}
    return generate


# ---------------------------------------------------------------- exit conditions (conditional edges)
def after_receive(state: AgentState) -> str:
    return "rejected" if state.get("outcome") == "invalid_question" else "valid"


def after_retrieve(state: AgentState) -> str:
    return "has_context" if state.get("context") else "no_context"
