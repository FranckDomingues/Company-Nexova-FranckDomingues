"""POST /agent/query and GET /agent/traces/{trace_id} — the compiled agent graph over HTTP (task 21).

No business logic here: the router invokes Agent.run() (the graph) and maps its outcome to HTTP. It lives next to
POST /knowledge/query (task 20), which keeps calling query() directly.

- 200 {"answer", "trace_id"}: generated answer, or the honest "no information" answer (no_context)
- 422 {"detail", "trace_id"}: the graph rejected the question (empty or too long) before retrieving
- 503 {"detail", "trace_id"}: a node failed; the cause is in the trace and the server log, never in the response
The trace (which nodes ran, in what order, what each produced, chunk scores) is for maintainers: manager/admin.

Task 24 (memory, on unless AGENT_MEMORY=off): the body takes an optional `conversation_id` and the answer returns it —
the client sends it back on the next turn so a pending memory proposal can be approved, edited or rejected. A
proposal can only be resolved by the user who saw it (actor = the user's opaque user_uuid, never the e-mail).
GET /agent/memory and GET /agent/memory/audit expose the approved memories and the append-only audit log to
manager/admin; there is no endpoint that writes a memory outside the propose → explicit approval flow.
"""

from __future__ import annotations

import logging
import threading
import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.auth import CurrentUser, require_roles

from .support import load_scopes
from .runner import Agent, AgentRunFailed, build_agent

logger = logging.getLogger("nexova.agent")
router = APIRouter(prefix="/agent", tags=["Agent"])
TRACE_ID = re.compile(r"^[0-9a-f]{32}$")
UNAVAILABLE = "El agente no está disponible en este momento. Inténtalo de nuevo más tarde."

CONVERSATION_ID = r"^[0-9a-f]{32}$"


_agent = build_agent()   # compiled once, when the API starts; a structural error stops the start-up


_scopes = load_scopes()
_account_agents: dict[str, Agent] = {}
_account_lock = threading.Lock()


def get_agent(user: CurrentUser) -> Agent:
    scope = _scopes.get(f"user:{user.get('user_uuid')}")
    if scope is None:
        return _agent
    with _account_lock:
        if scope.account not in _account_agents:
            _account_agents[scope.account] = build_agent(scope)
        return _account_agents[scope.account]


AgentDep = Annotated[Agent, Depends(get_agent)]


class AgentQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(max_length=4000, description="Pregunta de soporte; el grafo valida si se puede responder")
    conversation_id: str | None = Field(default=None, pattern=CONVERSATION_ID,
                                        description="Devuelto por la respuesta anterior; agrupa los turnos (memoria)")


class AgentAnswer(BaseModel):
    answer: str
    trace_id: str
    conversation_id: str | None = None


@router.post("/query", response_model=AgentAnswer, response_model_exclude_none=True,
             responses={422: {"description": "Pregunta rechazada por el grafo"}, 503: {"description": "Fallo de un nodo"}})
def agent_query(body: AgentQuestion, user: CurrentUser, agent: AgentDep) -> Any:
    actor = f"user:{user.get('user_uuid') or user.get('id')}"
    try:
        run = agent.run(body.question, conversation_id=body.conversation_id, actor=actor)
    except AgentRunFailed as exc:
        logger.error("agent run %s failed in node %s", exc.trace_id, exc.node)
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"detail": UNAVAILABLE, "trace_id": exc.trace_id})
    except Exception as exc:  # noqa: BLE001 - e.g. the trace file is not writable: still no stack trace to the client
        logger.error("agent run failed before the graph: %s", type(exc).__name__)
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"detail": UNAVAILABLE})
    if run.outcome == "invalid_question":
        return JSONResponse(status_code=422, content={"detail": run.answer, "trace_id": run.trace_id})
    return {"answer": run.answer, "trace_id": run.trace_id, "conversation_id": run.conversation_id}


@router.get("/traces/{trace_id}", dependencies=[Depends(require_roles("manager", "admin"))])
def agent_trace(trace_id: str, agent: AgentDep) -> dict[str, Any]:
    if not TRACE_ID.match(trace_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trace not found")
    events = agent.trace(trace_id)
    if not events:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trace not found")
    return {"trace_id": trace_id, "events": events, "checkpoints": agent.checkpoints(trace_id)}


def _memory_of(agent: Agent):
    if agent.memory is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent memory is disabled")
    return agent.memory.store


@router.get("/memory", dependencies=[Depends(require_roles("manager", "admin"))])
def agent_memory(agent: AgentDep) -> dict[str, Any]:
    """Active (approved) memories: what the agent can recall right now."""
    return {"memories": _memory_of(agent).active_memories()}


@router.get("/memory/audit", dependencies=[Depends(require_roles("manager", "admin"))])
def agent_memory_audit(agent: AgentDep, conversation_id: str | None = None) -> dict[str, Any]:
    """Append-only audit log of the memory flow, optionally for one conversation."""
    if conversation_id is not None and not re.match(CONVERSATION_ID, conversation_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return {"events": _memory_of(agent).audit_log(conversation_id)}
