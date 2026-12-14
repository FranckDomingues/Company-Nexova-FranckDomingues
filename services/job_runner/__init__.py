"""job_runner — state of the scheduled background jobs in public.job_runs (infra/migrations/0006_job_runs.sql).

State machine (one row per execution):

    pending ──start_run──► processing ──finish_run──► completed
                                      └──fail_run────► failed

- The lock IS the 'processing' state: the partial unique index ux_job_runs_one_processing allows a single
  processing row per job_name, so when two instances race, the database lets exactly one start_run win and
  the other gets LockHeld. No separate lock table, column or flag.
- Per-day idempotency: has_completed_for_date(job_name, target_date).
- A run that dies without reaching its `finally` (SIGKILL, power loss) is closed by mark_stale_runs on the
  next start, so no row stays 'processing' forever.

SQLAlchemy only — no FastAPI, no Prefect, no Pandas — so a cron script can import it without the API.
The SQL is portable (PostgreSQL in production, SQLite in the unit tests).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError

PENDING, PROCESSING, COMPLETED, FAILED = "pending", "processing", "completed", "failed"
STATUSES = (PENDING, PROCESSING, COMPLETED, FAILED)
MAX_ERROR_LENGTH = 2000


class LockHeld(RuntimeError):
    """Another execution of the same job is already 'processing'."""


def make_engine(url: str) -> Engine:
    """PostgreSQL URLs use psycopg 3 (the pipeline environment ships no psycopg2); others go as they are."""
    parsed = make_url(url)
    if parsed.drivername == "postgres" or parsed.drivername.startswith("postgresql"):
        parsed = parsed.set(drivername="postgresql+psycopg")
    return create_engine(parsed, pool_pre_ping=True)


def _json(value: dict[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(value, default=str, ensure_ascii=False)


def create_run(engine: Engine, job_name: str, target_date: date) -> int:
    """New execution in 'pending'. Returns its id."""
    with engine.begin() as conn:
        return int(conn.execute(text(
            "INSERT INTO job_runs (job_name, target_date, status) VALUES (:job_name, :target_date, 'pending') RETURNING id"),
            {"job_name": job_name, "target_date": target_date}).scalar_one())


def start_run(engine: Engine, run_id: int) -> None:
    """pending → processing (takes the lock). Raises LockHeld if another run of the job is processing."""
    try:
        with engine.begin() as conn:
            moved = conn.execute(text(
                "UPDATE job_runs SET status = 'processing', started_at = CURRENT_TIMESTAMP "
                "WHERE id = :id AND status = 'pending'"), {"id": run_id}).rowcount
    except IntegrityError:
        raise LockHeld("another execution of this job is processing") from None
    if moved != 1:
        raise RuntimeError(f"job_runs {run_id} is not pending")


def finish_run(engine: Engine, run_id: int, details: dict[str, Any] | None = None) -> None:
    """processing → completed (releases the lock)."""
    with engine.begin() as conn:
        moved = conn.execute(text(
            "UPDATE job_runs SET status = 'completed', finished_at = CURRENT_TIMESTAMP, details = :details "
            "WHERE id = :id AND status = 'processing'"), {"id": run_id, "details": _json(details)}).rowcount
    if moved != 1:
        raise RuntimeError(f"job_runs {run_id} is not processing")


def fail_run(engine: Engine, run_id: int, error: str, details: dict[str, Any] | None = None) -> None:
    """pending | processing → failed with the error message (releases the lock). Never left 'processing'."""
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE job_runs SET status = 'failed', finished_at = CURRENT_TIMESTAMP, error_message = :error, "
            "details = :details WHERE id = :id AND status IN ('pending', 'processing')"),
            {"id": run_id, "error": error[:MAX_ERROR_LENGTH], "details": _json(details)})


def has_processing_lock(engine: Engine, job_name: str) -> bool:
    """True if an execution of job_name is 'processing' right now."""
    with engine.connect() as conn:
        return conn.execute(text("SELECT 1 FROM job_runs WHERE job_name = :job_name AND status = 'processing' LIMIT 1"),
                            {"job_name": job_name}).first() is not None


def has_completed_for_date(engine: Engine, job_name: str, target_date: date) -> bool:
    """True if job_name already completed for target_date (per-day idempotency; job_name alone is not enough)."""
    with engine.connect() as conn:
        return conn.execute(text(
            "SELECT 1 FROM job_runs WHERE job_name = :job_name AND target_date = :target_date AND status = 'completed' LIMIT 1"),
            {"job_name": job_name, "target_date": target_date}).first() is not None


def mark_stale_runs(engine: Engine, job_name: str, stale_after: timedelta, now: datetime | None = None) -> int:
    """'processing' rows older than stale_after belong to a process that died without its `finally`
    (SIGKILL, reboot): mark them failed so they stop holding the lock. Returns how many."""
    cutoff = (now or datetime.now(timezone.utc)) - stale_after
    with engine.begin() as conn:
        return conn.execute(text(
            "UPDATE job_runs SET status = 'failed', finished_at = CURRENT_TIMESTAMP, "
            "error_message = 'abandoned: still processing after the stale timeout (process killed?)' "
            "WHERE job_name = :job_name AND status = 'processing' AND started_at < :cutoff"),
            {"job_name": job_name, "cutoff": cutoff}).rowcount


def get_run(engine: Engine, run_id: int) -> dict[str, Any] | None:
    with engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM job_runs WHERE id = :id"), {"id": run_id}).mappings().first()
    return dict(row) if row else None


def list_runs(engine: Engine, job_name: str, limit: int = 20) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(
            "SELECT * FROM job_runs WHERE job_name = :job_name ORDER BY id DESC LIMIT :limit"),
            {"job_name": job_name, "limit": limit}).mappings()]
