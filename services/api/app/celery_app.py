"""Celery application of the Nexova API (ticket DEV-55): Redis as broker and as result backend.

Producer: the API (POST /api/incidents/analyze enqueues). Consumer: a separate worker process, never FastAPI:

    cd services/api && celery -A app.celery_app worker -E --loglevel=INFO --concurrency=2   # start
    Ctrl-C (warm shutdown: finishes the running task) · docker compose stop worker          # stop

Both read REDIS_URL (e.g. redis://redis:6379/0 in Compose). Without REDIS_URL the queue is disabled and the
API keeps analysing synchronously (CI, the current VPS stack, which has no Redis).

Producer/consumer rules applied:
  * light messages: tasks receive identifiers only (an upload_id), never file contents;
  * ACK only after success: task_acks_late + task_reject_on_worker_lost → if the worker dies mid-task the
    message goes back to the queue instead of being lost;
  * every task has a timeout: soft 120 s (raises inside the task) and hard 150 s (the child is killed).
"""

from __future__ import annotations

import os

from celery import Celery

QUEUE_NAME = "nexova"


def redis_url() -> str:
    return os.getenv("REDIS_URL", "").strip()


def queue_enabled() -> bool:
    """The API enqueues only when a broker is configured; INCIDENT_ANALYSIS_ASYNC=0 forces the old path."""
    return bool(redis_url()) and os.getenv("INCIDENT_ANALYSIS_ASYNC", "1") != "0"


app = Celery("nexova", include=["app.tasks.incident_analysis"])
app.conf.update(
    broker_url=redis_url() or "memory://",
    result_backend=redis_url() or "cache+memory://",
    task_default_queue=QUEUE_NAME,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,          # a long task never holds other messages hostage
    task_track_started=True,               # GET /tasks/{id} can report "started"
    task_soft_time_limit=120,
    task_time_limit=150,
    result_expires=24 * 3600,
    result_extended=True,                  # task name/args stored with the result (Flower, debugging)
    worker_send_task_events=True,          # Flower: received / started / succeeded / failed / retried
    task_send_sent_event=True,
    broker_connection_retry_on_startup=True,
    # Redis visibility timeout above the hard time limit, so an unacked long task is not redelivered early.
    broker_transport_options={"visibility_timeout": 3600},
)
