"""Database access of the business performance pipeline: engine, run log, extraction and idempotent load.

Shared by the Prefect flow (data/pipelines/pipeline.py) and by the read/trigger functions the API imports
(queries.py, triggers.py). It imports neither Prefect nor Pandas at module level, so services/reporting/
can use it inside the 256 MB API container without loading either.

Tables (infra/migrations/0005_reporting_schema.sql):
  reporting.weekly_office_program_performance — destination (data-pipelines BRIEFING §5)
  reporting.pipeline_runs                     — run log, phase checkpoint, one-running-run guard
Source (read only): public.telemetry_events, public.inventory_asset_entries, public.inventory_asset_exits.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Connection, Engine, make_url
from sqlalchemy.exc import IntegrityError

if TYPE_CHECKING:  # pragma: no cover
    import pandas as pd

PIPELINE_NAME = "weekly_office_program_performance"
DESTINATION = "reporting.weekly_office_program_performance"
SOURCE_EVENT_TYPES = ("inbound_order_created", "outbound_order_created",
                      "stock_threshold_triggered", "kit_cost_variance_detected")
STALE_RUN_MINUTES = 15
KPI_COLUMNS = ("total_material_cost", "kits_delivered_count", "shortage_events_count", "cost_variance_events_count")


class RunAlreadyRunning(RuntimeError):
    """Another run of this pipeline holds the 'running' slot (partial unique index)."""

    def __init__(self, run_id: str | None):
        super().__init__(f"A pipeline run is already in progress: {run_id}")
        self.run_id = run_id


# ---------------------------------------------------------------- engine
def database_url(raw: str | None = None) -> URL:
    """REPORTING_DATABASE_URL (or DATABASE_URL, the API's): PostgreSQL only, TLS required, never logged."""
    value = (raw if raw is not None else os.environ.get("REPORTING_DATABASE_URL") or os.environ.get("DATABASE_URL", "")).strip()
    if not value:
        raise RuntimeError("REPORTING_DATABASE_URL or DATABASE_URL is required")
    try:
        url = make_url(value)
    except Exception:
        raise RuntimeError("The reporting database URL is not a valid SQLAlchemy URL") from None
    if url.drivername == "postgres" or url.drivername.startswith("postgresql"):
        # postgresql:// or postgresql+psycopg2:// (the API's DATABASE_URL): the pipeline env ships psycopg 3 only
        url = url.set(drivername="postgresql+psycopg")
    if url.get_backend_name() != "postgresql":
        raise RuntimeError("The reporting pipeline needs PostgreSQL")
    return url.update_query_dict({"sslmode": "require"})


def make_engine(raw_url: str | None = None) -> Engine:
    return create_engine(database_url(raw_url), pool_pre_ping=True)


# ---------------------------------------------------------------- windows
def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def resolve_window(week_start: date | None, lookback_weeks: int, trigger: str, today: date | None = None) -> tuple[date, date]:
    """[window_start, window_end) as Mondays. Default last week: the closed week for the scheduled run
    (Monday 05:00 UTC), the current week for manual runs; plus lookback_weeks − 1 earlier weeks."""
    if lookback_weeks < 1 or lookback_weeks > 104:
        raise ValueError("lookback_weeks must be between 1 and 104")
    if week_start is not None and week_start.weekday() != 0:
        raise ValueError("week_start must be a Monday (ISO week start)")
    current = monday(today or datetime.now(timezone.utc).date())
    last = week_start or (current - timedelta(days=7) if trigger == "scheduled" else current)
    return last - timedelta(days=7 * (lookback_weeks - 1)), last + timedelta(days=7)


def weeks_in(window_start: date, window_end: date) -> list[date]:
    return [window_start + timedelta(days=7 * i) for i in range((window_end - window_start).days // 7)]


def _utc_midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


# ---------------------------------------------------------------- run log (reporting.pipeline_runs)
def mark_abandoned_runs(conn: Connection, stale_minutes: int = STALE_RUN_MINUTES) -> int:
    """Runs still 'running' without a heartbeat for stale_minutes died without reporting (crash, OOM)."""
    result = conn.execute(text("""
        UPDATE reporting.pipeline_runs
           SET status = 'failed', finished_at = now(),
               error_message = coalesce(error_message, 'abandoned: no heartbeat for ' || :minutes || ' minutes')
         WHERE pipeline_name = :name AND status = 'running'
           AND heartbeat_at < now() - make_interval(mins => :minutes)
    """), {"name": PIPELINE_NAME, "minutes": stale_minutes})
    return result.rowcount or 0


def start_run(engine: Engine, trigger: str, window_start: date, window_end: date,
              requested_by: str | None = None, stale_minutes: int = STALE_RUN_MINUTES) -> str:
    """Insert the 'running' row and return run_id. Raises RunAlreadyRunning if another run is active."""
    with engine.begin() as conn:
        mark_abandoned_runs(conn, stale_minutes)
    try:
        with engine.begin() as conn:
            return str(conn.execute(text("""
                INSERT INTO reporting.pipeline_runs (pipeline_name, trigger, requested_by, window_start, window_end)
                VALUES (:name, :trigger, :requested_by, :window_start, :window_end) RETURNING run_id
            """), {"name": PIPELINE_NAME, "trigger": trigger, "requested_by": requested_by,
                   "window_start": window_start, "window_end": window_end}).scalar_one())
    except IntegrityError:
        with engine.connect() as conn:
            running = conn.execute(text(
                "SELECT run_id FROM reporting.pipeline_runs WHERE pipeline_name = :name AND status = 'running'"
            ), {"name": PIPELINE_NAME}).scalar()
        raise RunAlreadyRunning(str(running) if running else None) from None


_RUN_FIELDS = {"phase", "prefect_flow_run_id", "events_extracted", "events_deduplicated", "events_rejected",
               "rows_computed", "rows_upserted", "rows_removed", "source_max_timestamp", "reconciliation",
               "optional_steps", "error_message", "error_details", "status", "finished_at"}
_JSON_FIELDS = {"reconciliation", "optional_steps", "error_details"}
DB_NOW = "db-now"  # sentinel: let PostgreSQL stamp the time


def update_run(engine: Engine, run_id: str, **fields: Any) -> None:
    """Update the run row and its heartbeat (a phase change is a heartbeat)."""
    unknown = set(fields) - _RUN_FIELDS
    if unknown:
        raise ValueError(f"Unknown run fields: {sorted(unknown)}")
    assignments = ["heartbeat_at = clock_timestamp()"]
    params: dict[str, Any] = {"run_id": run_id}
    for name, value in fields.items():
        if name == "finished_at" and value == DB_NOW:
            # started_at/heartbeat_at come from the database clock: finished_at must too (never the client's)
            assignments.append("finished_at = clock_timestamp()")
            continue
        if name in _JSON_FIELDS:
            assignments.append(f"{name} = CAST(:{name} AS jsonb)")
            value = None if value is None else json.dumps(value, default=str)
        else:
            assignments.append(f"{name} = :{name}")
        params[name] = value
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE reporting.pipeline_runs SET {', '.join(assignments)} WHERE run_id = :run_id"), params)


def finish_run(engine: Engine, run_id: str, **fields: Any) -> None:
    update_run(engine, run_id, status="completed", phase="done", finished_at=DB_NOW, **fields)


def fail_run(engine: Engine, run_id: str, error_message: str, error_details: dict | None = None) -> None:
    # Keep the phase where it failed (checkpoint) and only a sanitized message: never the connection URL.
    update_run(engine, run_id, status="failed", finished_at=DB_NOW,
               error_message=sanitize_error(error_message), error_details=error_details)


def sanitize_error(message: str, limit: int = 500) -> str:
    cleaned = message
    for marker in ("postgresql://", "postgresql+psycopg://", "postgres://"):
        if marker in cleaned:
            cleaned = cleaned.split(marker)[0] + "[database url redacted]"
    return cleaned[:limit]


def run_window(engine: Engine, run_id: str) -> tuple[date, date, str, str | None]:
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT window_start, window_end, trigger, requested_by FROM reporting.pipeline_runs WHERE run_id = :id"
        ), {"id": run_id}).one()
    return row.window_start, row.window_end, row.trigger, row.requested_by


# ---------------------------------------------------------------- extraction (read only)
def extract_events(engine: Engine, window_start: date, window_end: date) -> "pd.DataFrame":
    """The 4 source event types in [window_start, window_end) by event timestamp, in a READ ONLY transaction."""
    import pandas as pd

    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows = conn.execute(text("""
            SELECT id, "timestamp", event_type, tags
              FROM public.telemetry_events
             WHERE event_type = ANY(:types)
               AND "timestamp" >= :window_start AND "timestamp" < :window_end
             ORDER BY "timestamp", id
        """), {"types": list(SOURCE_EVENT_TYPES), "window_start": _utc_midnight(window_start),
               "window_end": _utc_midnight(window_end)}).mappings().all()
        conn.rollback()
    return pd.DataFrame([dict(r) for r in rows], columns=["id", "timestamp", "event_type", "tags"])


def count_domain_orders(engine: Engine, window_start: date, window_end: date) -> dict[str, dict[str, dict[str, int]]]:
    """Real orders per office and ISO week in the domain tables (read only), for the reconciliation."""
    counts: dict[str, dict[str, dict[str, int]]] = {}
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        for kind, table in (("inbound_orders", "inventory_asset_entries"), ("outbound_orders", "inventory_asset_exits")):
            for office, week, n in conn.execute(text(f"""
                SELECT lower(office), date_trunc('week', created_at)::date, count(*)
                  FROM public.{table}
                 WHERE created_at >= :window_start AND created_at < :window_end
                 GROUP BY 1, 2
            """), {"window_start": _utc_midnight(window_start), "window_end": _utc_midnight(window_end)}):
                counts.setdefault(office, {}).setdefault(week.isoformat(), {})[kind] = int(n)
        conn.rollback()
    return counts


# ---------------------------------------------------------------- load (idempotent)
def load_weekly_rows(engine: Engine, rows: list[dict[str, Any]], weeks: list[date],
                     fault: str | None = None) -> dict[str, int]:
    """Upsert the recomputed weeks in ONE transaction (PIPELINE_DESIGN.md §7, §9).

    - pg_advisory_xact_lock serializes concurrent loads.
    - INSERT … ON CONFLICT (office, programme_id, week_start) DO UPDATE, relying on the BRIEFING's unique key;
      the update only fires when a KPI changed, so a re-run over the same data leaves every row (and its
      computed_at) exactly as it was.
    - Rows of the recomputed weeks whose key is no longer in the result are deleted (only in this table).
    Any error rolls the whole transaction back: the table keeps the previous good version.
    `fault` is a test hook (PIPELINE_FAULT_INJECTION=load_after_upsert) that fails after the upsert, before COMMIT.
    """
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:lock))"), {"lock": DESTINATION})
        changed = 0
        for row in rows:
            changed += conn.execute(text(f"""
                INSERT INTO {DESTINATION} AS t (office, programme_id, week_start, total_material_cost,
                    kits_delivered_count, shortage_events_count, cost_variance_events_count, currency)
                VALUES (:office, :programme_id, :week_start, :total_material_cost,
                    :kits_delivered_count, :shortage_events_count, :cost_variance_events_count, :currency)
                ON CONFLICT (office, programme_id, week_start) DO UPDATE SET
                    total_material_cost = EXCLUDED.total_material_cost,
                    kits_delivered_count = EXCLUDED.kits_delivered_count,
                    shortage_events_count = EXCLUDED.shortage_events_count,
                    cost_variance_events_count = EXCLUDED.cost_variance_events_count,
                    currency = EXCLUDED.currency,
                    computed_at = now()
                WHERE (t.total_material_cost, t.kits_delivered_count, t.shortage_events_count,
                       t.cost_variance_events_count, t.currency)
                      IS DISTINCT FROM
                      (EXCLUDED.total_material_cost, EXCLUDED.kits_delivered_count, EXCLUDED.shortage_events_count,
                       EXCLUDED.cost_variance_events_count, EXCLUDED.currency)
            """), row).rowcount or 0
        if fault == "load_after_upsert":
            raise RuntimeError("fault injection: load failed after the upsert, before COMMIT")
        removed = conn.execute(text(f"""
            DELETE FROM {DESTINATION} t
             WHERE t.week_start = ANY(:weeks)
               AND NOT EXISTS (
                   SELECT 1 FROM unnest(CAST(:offices AS text[]), CAST(:programmes AS text[]), CAST(:row_weeks AS date[]))
                          AS k(office, programme_id, week_start)
                    WHERE k.office = t.office AND k.programme_id = t.programme_id AND k.week_start = t.week_start)
        """), {"weeks": weeks, "offices": [r["office"] for r in rows],
               "programmes": [r["programme_id"] for r in rows], "row_weeks": [r["week_start"] for r in rows]}).rowcount or 0
    return {"rows_upserted": changed, "rows_unchanged": len(rows) - changed, "rows_removed": removed}


def run_as_dict(row: Any) -> dict[str, Any]:
    data = dict(row._mapping)
    for key, value in data.items():
        if isinstance(value, UUID):
            data[key] = str(value)
    return data
