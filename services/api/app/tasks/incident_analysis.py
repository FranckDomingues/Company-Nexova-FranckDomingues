"""Task nexova.analyze_incident_upload — the incident CSV analysis, run by the worker (ticket DEV-55).

Message: {"upload_id": "<32 hex>"} — an identifier only; the worker reads the file from INCIDENT_UPLOAD_DIR.

Failure policy:
  * transient errors (I/O, connection, timeout) → automatic retry with exponential backoff:
    countdown = INCIDENT_TASK_RETRY_BASE_SECONDS × 2^retries (5 s, 10 s, 20 s by default), never immediately;
  * max_retries=3 → after the 4th failed attempt the task goes to the DLQ (reason max_retries_exceeded);
  * permanent errors (invalid CSV, missing upload, soft time limit) → straight to the DLQ (reason
    non_retryable): retrying cannot fix them.
In both DLQ cases the task ends in FAILURE with a public error code; the full error is in the log and the DLQ.

Every attempt logs task_id, attempt, resulting state and duration; failures add the full error message.
Test/demo hook: INCIDENT_TASK_FAIL_ATTEMPTS=N makes the first N attempts of every task fail with a transient
error (N=2 → retried twice then succeeds; N≥4 → DLQ).
"""

from __future__ import annotations

import csv
import logging
import os
import time

from celery.exceptions import SoftTimeLimitExceeded

from app.celery_app import app
from app.dead_letters import record_dead_letter
from app.incident_uploads import upload_path

logger = logging.getLogger("nexova.tasks")
TASK_NAME = "nexova.analyze_incident_upload"
MAX_RETRIES = 3


class TransientTaskError(RuntimeError):
    """A failure worth retrying (also raised by the INCIDENT_TASK_FAIL_ATTEMPTS hook)."""


class IncidentTaskFailed(Exception):
    """Terminal failure; the message is a public code: invalid_csv | upload_missing | timeout | processing_failed."""


TRANSIENT = (TransientTaskError, ConnectionError, TimeoutError, OSError)


def retry_countdown(retries: int) -> int:
    base = int(os.getenv("INCIDENT_TASK_RETRY_BASE_SECONDS", "5"))
    return base * 2 ** retries


def classify(exc: BaseException) -> tuple[bool, str]:
    """(retryable, public code)."""
    if isinstance(exc, FileNotFoundError):
        return False, "upload_missing"
    if isinstance(exc, SoftTimeLimitExceeded):
        return False, "timeout"
    if isinstance(exc, (ValueError, UnicodeError, csv.Error)):
        return False, "invalid_csv"
    if isinstance(exc, TRANSIENT):
        return True, "processing_failed"
    return False, "processing_failed"


def _injected_failure(attempt: int) -> None:
    failing = int(os.getenv("INCIDENT_TASK_FAIL_ATTEMPTS", "0") or 0)
    if attempt <= failing:
        raise TransientTaskError(f"injected transient failure on attempt {attempt} (INCIDENT_TASK_FAIL_ATTEMPTS={failing})")


@app.task(bind=True, name=TASK_NAME, max_retries=MAX_RETRIES)
def analyze_incident_upload(self, upload_id: str) -> dict:
    from app.incident_analysis import analyze_file  # loads scripts/analyze.py once per worker process

    attempt = self.request.retries + 1
    started = time.perf_counter()
    log = {"task_id": self.request.id, "task": TASK_NAME, "attempt": f"{attempt}/{MAX_RETRIES + 1}", "upload_id": upload_id}
    fmt = " ".join(f"{key}=%s" for key in log)
    logger.info(fmt + " state=STARTED", *log.values())
    try:
        _injected_failure(attempt)
        path = upload_path(upload_id)
        result = analyze_file(path)
    except Exception as exc:  # noqa: BLE001 - classified below; never swallowed
        duration_ms = round((time.perf_counter() - started) * 1000)
        error = f"{exc.__class__.__name__}: {exc}"
        retryable, code = classify(exc)
        if retryable and self.request.retries < MAX_RETRIES:
            countdown = retry_countdown(self.request.retries)
            logger.warning(fmt + " state=RETRY duration_ms=%s next_attempt_in_s=%s error=%s",
                           *log.values(), duration_ms, countdown, error)
            raise self.retry(exc=exc, countdown=countdown)
        reason = "max_retries_exceeded" if retryable else "non_retryable"
        logger.error(fmt + " state=FAILURE duration_ms=%s reason=%s dlq=task_dead_letters error=%s",
                     *log.values(), duration_ms, reason, error, exc_info=True)
        try:
            record_dead_letter(self.request.id, TASK_NAME, attempt, MAX_RETRIES, reason, error, {"upload_id": upload_id})
        except Exception as dlq_exc:  # noqa: BLE001 - the task must still fail visibly
            logger.critical(fmt + " DLQ write failed: %s: %s", *log.values(), dlq_exc.__class__.__name__, dlq_exc)
        raise IncidentTaskFailed(code) from None
    duration_ms = round((time.perf_counter() - started) * 1000)
    logger.info(fmt + " state=SUCCESS duration_ms=%s analysis_id=%s total=%s", *log.values(), duration_ms,
                result["analysis_id"], result["total"])
    path.unlink(missing_ok=True)  # analysed: the upload is no longer needed (DLQ uploads are kept for replay)
    return result
