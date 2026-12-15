"""Graph state: the minimum a node needs to decide the next step.

No conversation history: every question to the sales/support assistant is answered on its own (the RAG of
task 20 is single-turn too), so a history would only add tokens and a way for one prospect's data to leak into
another answer. The trace (tracing.py) and the checkpoints keep what happened; the state does not.

Task 22 adds the source plan (incident_query / rag_question) and the tool result: the routing functions need them,
and the respond node joins the tool part and the RAG part of a mixed question.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

Outcome = Literal["invalid_question", "no_context", "answered"]


class AgentState(TypedDict, total=False):
    question: str                          # the user's question, normalized by receive_question
    incident_query: dict[str, Any] | None  # planned incident tool input (IncidentLookupInput fields) or None
    rag_question: str | None               # the part of the question for the knowledge base, or None
    incident_result: dict[str, Any]        # IncidentLookupOutput of the tool (status ok / not_found / unavailable)
    context: list[dict[str, Any]]          # retrieve() payloads that passed min_score
    rag_answer: str                        # generate_answer() output, or the honest no-context answer
    answer: str                            # final text for the user (or why the question was rejected)
    outcome: Outcome                       # how the run ended; drives the endpoint's status code


STATE_KEYS = frozenset(AgentState.__annotations__)
