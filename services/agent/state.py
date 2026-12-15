"""Graph state: the minimum a node needs to decide the next step.

No conversation history: every question to the sales assistant is answered on its own from the knowledge base
(the RAG of task 20 is single-turn too), so a history would only add tokens and a way for one prospect's data to
leak into another answer. The trace (tracing.py) and the checkpoints keep what happened; the state does not.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

Outcome = Literal["invalid_question", "no_context", "answered"]


class AgentState(TypedDict, total=False):
    question: str                    # the SDR's question, normalized by receive_question
    context: list[dict[str, Any]]    # retrieve() payloads that passed min_score (source_document, section, text, score…)
    answer: str                      # final text for the user (or why the question was rejected)
    outcome: Outcome                 # how the run ended; drives the endpoint's status code


STATE_KEYS = frozenset(AgentState.__annotations__)
