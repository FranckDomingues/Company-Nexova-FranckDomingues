"""Dead Letter Queue of the Celery tasks (ticket DEV-55): table public.task_dead_letters (migration 0007).

A task lands here when it can no longer be processed: its retries are exhausted (max_retries=3, so 4 attempts)
or its error is permanent (an invalid CSV is not fixed by retrying). One row per task_id, with the attempt
number, the error and the timestamp.

Database: DLQ_DATABASE_URL — by decision of task 15, a LOCAL PostgreSQL only (0007 is not applied to
Supabase). A Supabase host is refused on purpose. SQLAlchemy Core with portable SQL, so tests use SQLite.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (BigInteger, Column, DateTime, Integer, MetaData, Table, Text, create_engine, insert,
                        select)
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError

metadata = MetaData()
task_dead_letters = Table(
    "task_dead_letters", metadata,
    Column("id", BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    Column("task_id", Text, nullable=False, unique=True),
    Column("task_name", Text, nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("max_retries", Integer, nullable=False),
    Column("reason", Text, nullable=False),        # max_retries_exceeded | non_retryable
    Column("error_message", Text, nullable=False),
    Column("task_args", Text, nullable=False),    # JSON of the message arguments: identifiers only
    Column("failed_at", DateTime(timezone=True), nullable=False),
)

_engine: Engine | None = None


class DeadLetterStoreUnavailable(RuntimeError):
    pass


def dlq_engine() -> Engine:
    global _engine
    if _engine is None:
        url = os.getenv("DLQ_DATABASE_URL", "").strip()
        if not url:
            raise DeadLetterStoreUnavailable("DLQ_DATABASE_URL is not set")
        host = make_url(url).host or ""
        if "supabase" in host:
            raise DeadLetterStoreUnavailable("the DLQ lives in a local PostgreSQL only, not in Supabase")
        _engine = create_engine(url, pool_pre_ping=True)
    return _engine


def record_dead_letter(task_id: str, task_name: str, attempt: int, max_retries: int, reason: str,
                       error_message: str, task_args: dict[str, Any], engine: Engine | None = None) -> bool:
    """Insert the dead letter. Idempotent per task_id (a redelivered message is not recorded twice): returns
    False when the row already existed."""
    engine = engine or dlq_engine()
    row = {"task_id": task_id, "task_name": task_name, "attempt": attempt, "max_retries": max_retries,
           "reason": reason, "error_message": error_message, "task_args": json.dumps(task_args, sort_keys=True),
           "failed_at": datetime.now(timezone.utc)}
    try:
        with engine.begin() as connection:
            connection.execute(insert(task_dead_letters).values(**row))
    except IntegrityError:
        return False
    return True


def get_dead_letter(task_id: str, engine: Engine | None = None) -> dict[str, Any] | None:
    engine = engine or dlq_engine()
    with engine.connect() as connection:
        row = connection.execute(select(task_dead_letters).where(task_dead_letters.c.task_id == task_id)).mappings().first()
    return dict(row) if row else None
