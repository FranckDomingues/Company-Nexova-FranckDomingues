"""Read functions behind GET /reporting/weekly-office-program-performance and GET /reporting/pipeline-runs/latest.

Only SQLAlchemy: no Prefect, no Pandas, no ETL. services/reporting/router.py imports these; the numbers
were already computed by the pipeline (data/pipelines/pipeline.py) into the reporting schema.
"""

from __future__ import annotations

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:  # loaded by file path from services/reporting/
    sys.path.insert(0, _HERE)
from reporting_store import DESTINATION, PIPELINE_NAME, run_as_dict  # noqa: E402

LATEST_RUN_FIELDS = ("run_id", "pipeline_name", "status", "phase", "trigger", "started_at", "finished_at",
                     "window_start", "window_end", "events_extracted", "events_deduplicated", "events_rejected",
                     "rows_computed", "rows_upserted", "rows_removed", "source_max_timestamp",
                     "reconciliation", "optional_steps", "error_message")


def get_latest_run(engine: Engine, pipeline_name: str = PIPELINE_NAME) -> dict[str, Any] | None:
    """Most recent run (any status) of the pipeline, or None if it never ran."""
    with engine.connect() as conn:
        row = conn.execute(text(f"""
            SELECT {', '.join(LATEST_RUN_FIELDS)} FROM reporting.pipeline_runs
             WHERE pipeline_name = :name ORDER BY started_at DESC, run_id LIMIT 1
        """), {"name": pipeline_name}).first()
    return run_as_dict(row) if row is not None else None


def latest_computed_week(engine: Engine) -> date | None:
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT max(week_start) FROM {DESTINATION}")).scalar()


def get_weekly_performance(engine: Engine, week_start: date | None = None) -> dict[str, Any]:
    """BRIEFING §6 contract: {week_start, entries: [...]} for one ISO week (default: latest computed week)."""
    week = week_start or latest_computed_week(engine)
    entries: list[dict[str, Any]] = []
    if week is not None:
        with engine.connect() as conn:
            rows = conn.execute(text(f"""
                SELECT office, programme_id, total_material_cost, kits_delivered_count, shortage_events_count,
                       cost_variance_events_count, currency
                  FROM {DESTINATION} WHERE week_start = :week ORDER BY office, programme_id
            """), {"week": week}).mappings().all()
        entries = [{**row, "total_material_cost": float(Decimal(row["total_material_cost"]).quantize(Decimal("0.01")))}
                   for row in rows]
    return {"week_start": week, "entries": entries}
