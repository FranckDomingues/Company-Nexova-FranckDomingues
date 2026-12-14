"""GET /tasks/{task_id} — state of a queued task, read from the Celery result backend in Redis (ticket DEV-55).

status is the real Celery state in lower case: pending (queued, or an unknown id: Celery cannot tell them
apart), started, retry (waiting for its next attempt after a transient failure), success, failure.
result: the analysis when success; {"error": "<code>"} when failure (full error in the worker log and the
DLQ, never in the response); null otherwise.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from celery.result import AsyncResult
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.celery_app import app as celery_app, queue_enabled

router = APIRouter(prefix="/tasks", tags=["Tasks"])
_TASK_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class TaskStatus(BaseModel):
    task_id: str
    status: Literal["pending", "started", "retry", "success", "failure"]
    result: Any = None


def task_status(task_id: str) -> dict[str, Any]:
    outcome = AsyncResult(task_id, app=celery_app)
    state = outcome.state.lower()
    if state not in ("pending", "started", "retry", "success", "failure"):
        state = "started" if state in ("received",) else "failure" if state == "revoked" else "pending"
    result: Any = None
    if state == "success":
        result = outcome.result
    elif state == "failure":
        error = outcome.result
        code = str(error) if error.__class__.__name__ == "IncidentTaskFailed" else "processing_failed"
        result = {"error": code}
    return {"task_id": task_id, "status": state, "result": result}


@router.get("/{task_id}", response_model=TaskStatus)
def get_task(task_id: str) -> dict[str, Any]:
    if not queue_enabled():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The task queue is not configured (REDIS_URL)")
    if not _TASK_ID.match(task_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown task id")
    return task_status(task_id)
