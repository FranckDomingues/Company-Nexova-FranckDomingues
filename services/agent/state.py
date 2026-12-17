"""Graph state: the minimum a node needs to decide the next step.

No conversation history: every question to the sales/support assistant is answered on its own (the RAG of
task 20 is single-turn too), so a history would only add tokens and a way for one prospect's data to leak into
another answer. The trace (tracing.py) and the checkpoints keep what happened; the state does not.

Task 22 adds the source plan (incident_query / rag_question) and the tool result: the routing functions need them,
and the respond node joins the tool part and the RAG part of a mixed question.

Task 24 (memory, optional: only when the Agent is built with an AgentMemory) adds the conversation keys. The state is
still per run: what survives between turns of a conversation is the pending proposal and the approved memories, and
those live in the MemoryStore (SQLite), keyed by conversation_id — not in the graph state or the checkpointer.
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

Outcome = Literal["invalid_question", "no_context", "answered", "memory_resolved", "guard_blocked", "guard_redirected"]


class AgentState(TypedDict, total=False):
    question: str                          # the user's question, normalized by receive_question
    incident_query: dict[str, Any] | None  # planned incident tool input (IncidentLookupInput fields) or None
    rag_question: str | None               # the part of the question for the knowledge base, or None
    incident_result: dict[str, Any]        # IncidentLookupOutput of the tool (status ok / not_found / unavailable)
    context: list[dict[str, Any]]          # retrieve() payloads that passed min_score
    rag_answer: str                        # generate_answer() output, or the honest no-context answer
    answer: str                            # final text for the user (or why the question was rejected)
    outcome: Outcome                       # how the run ended; drives the endpoint's status code
    is_statement: bool                     # planner: the message informs/corrects instead of asking (memory candidate)
    # ---- memory (task 24)
    trace_id: str                          # the run's trace id, recorded with a proposal (audit link)
    conversation_id: str                   # groups the turns of one conversation; keys the pending proposal
    actor: str | None                      # who is talking (opaque user id); a proposal is resolved only by its actor
    memory_decision: dict[str, Any]        # resolve_pending: how the user's reply resolved the pending proposal
    memories: list[dict[str, Any]]         # recall_memory: approved memories relevant to the question
    memory_proposal: dict[str, Any] | None # generate: the model's propuesta_memoria; propose_memory adds its status


STATE_KEYS = frozenset(AgentState.__annotations__)
