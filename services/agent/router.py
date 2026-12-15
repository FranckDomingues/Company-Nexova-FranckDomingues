"""POST /agent/query and GET /agent/traces/{trace_id} — the compiled agent graph over HTTP (task 21).

No business logic here: the router invokes Agent.run() (the graph) and maps its outcome to HTTP. It lives next to
POST /knowledge/query (task 20), which keeps calling query() directly.

- 200 {"answer", "trace_id"}: generated answer, or the honest "no information" answer (no_context)
- 422 {"detail", "trace_id"}: the graph rejected the question (empty or too long) before retrieving
- 503 {"detail", "trace_id"}: a node failed; the cause is in the trace and the server log, never in the response
The trace (which nodes ran, in what order, what each produced, chunk scores) is for maintainers: manager/admin.
"""

from __future__ import annotations

import logging
import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.auth import CurrentUser, require_roles

from .runner import Agent, AgentRunFailed

logger = logging.getLogger("nexova.agent")
router = APIRouter(prefix="/agent", tags=["Agent"])
TRACE_ID = re.compile(r"^[0-9a-f]{32}$")
UNAVAILABLE = "El agente no está disponible en este momento. Inténtalo de nuevo más tarde."

_agent = Agent()   # compiled once, when the API starts; a structural error stops the start-up


def get_agent() -> Agent:
    return _agent


AgentDep = Annotated[Agent, Depends(get_agent)]


class AgentQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(max_length=4000, description="Pregunta del SDR; el grafo valida si se puede responder")


class AgentAnswer(BaseModel):
    answer: str
    trace_id: str


@router.post("/query", response_model=AgentAnswer,
             responses={422: {"description": "Pregunta rechazada por el grafo"}, 503: {"description": "Fallo de un nodo"}})
def agent_query(body: AgentQuestion, _user: CurrentUser, agent: AgentDep) -> Any:
    try:
        run = agent.run(body.question)
    except AgentRunFailed as exc:
        logger.error("agent run %s failed in node %s: %s", exc.trace_id, exc.node, exc.__cause__)
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"detail": UNAVAILABLE, "trace_id": exc.trace_id})
    except Exception as exc:  # noqa: BLE001 - e.g. the trace file is not writable: still no stack trace to the client
        logger.error("agent run failed before the graph: %s: %s", type(exc).__name__, str(exc)[:300])
        return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={"detail": UNAVAILABLE})
    if run.outcome == "invalid_question":
        return JSONResponse(status_code=422, content={"detail": run.answer, "trace_id": run.trace_id})
    return {"answer": run.answer, "trace_id": run.trace_id}


@router.get("/traces/{trace_id}", dependencies=[Depends(require_roles("manager", "admin"))])
def agent_trace(trace_id: str, agent: AgentDep) -> dict[str, Any]:
    if not TRACE_ID.match(trace_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trace not found")
    events = agent.trace(trace_id)
    if not events:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Trace not found")
    return {"trace_id": trace_id, "events": events, "checkpoints": agent.checkpoints(trace_id)}
