"""Business performance pipeline against a LOCAL PostgreSQL — opt-in, never Supabase.

    PIPELINE_PG_LOCAL_URL=postgresql+psycopg://postgres:localdev@127.0.0.1:55432/nexova_pipeline \
      uv run --with "prefect>=3,<4" pytest -q tests/test_pipeline_postgres_local.py

Needs migrations 0003 and 0005 applied and Prefect installed; otherwise every test is skipped (CI has
neither). Each test writes its own synthetic events in its own past ISO week with a unique programme_id,
so runs never interfere (telemetry_events is append-only: those rows stay, as in production).
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

REPO = Path(__file__).resolve().parents[3]
URL = os.environ.get("PIPELINE_PG_LOCAL_URL", "")
LOCAL_HOSTS = ("@127.0.0.1", "@localhost")

pytestmark = pytest.mark.skipif(not URL or not any(h in URL for h in LOCAL_HOSTS),
                                reason="set PIPELINE_PG_LOCAL_URL to a local PostgreSQL to run")
prefect = pytest.importorskip("prefect") if URL else None


@pytest.fixture(scope="module")
def pipeline():
    os.environ["REPORTING_DATABASE_URL"] = URL
    spec = importlib.util.spec_from_file_location("pipeline_under_test", REPO / "data/pipelines/pipeline.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    # No 60 s waits in tests: the retry behaviour itself is configuration, shown in the evidence logs.
    module.load_weekly_performance = module.load_weekly_performance.with_options(retries=0)
    return module


@pytest.fixture
def engine(pipeline):
    return pipeline.store.make_engine(URL)


@pytest.fixture
def week(engine):
    """A unique past Monday + programme for this test."""
    with engine.connect() as conn:
        used = conn.execute(text("SELECT count(*) FROM reporting.pipeline_runs")).scalar() or 0
    monday = date(2020, 1, 6) + timedelta(days=7 * (used % 500 + 1))
    return monday, f"test-{uuid4().hex[:10]}"


def insert_events(engine, monday: date, programme: str, specs: list[tuple[str, dict]]) -> None:
    rows = []
    for i, (event_type, props) in enumerate(specs):
        tags = {"office": "valencia", "programme_id": programme, "currency": "EUR", "product_id": 1, **props,
                "_envelope": {"eventId": props.pop("_event_id", str(uuid4()))}}
        rows.append({"ts": datetime(monday.year, monday.month, monday.day, 9, tzinfo=timezone.utc) + timedelta(minutes=i),
                     "event_type": event_type, "tags": json.dumps(tags)})
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO public.telemetry_events ("timestamp", service, event_type, level, tags)
                             VALUES (:ts, 'backoffice', :event_type, 'info', CAST(:tags AS jsonb))"""), rows)


def table_rows(engine, monday: date, programme: str):
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text("""
            SELECT id, office, programme_id, week_start, total_material_cost, kits_delivered_count,
                   shortage_events_count, cost_variance_events_count, currency, computed_at
              FROM reporting.weekly_office_program_performance
             WHERE week_start = :w AND programme_id = :p ORDER BY office"""), {"w": monday, "p": programme}).mappings()]


def last_run(engine):
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT * FROM reporting.pipeline_runs ORDER BY started_at DESC LIMIT 1")).mappings().one())


def test_two_runs_over_the_same_data_leave_the_table_identical(pipeline, engine, week):
    monday, programme = week
    retry = str(uuid4())
    insert_events(engine, monday, programme, [
        ("inbound_order_created", {"order_id": 1, "total_cost_minor": 12345}),
        ("outbound_order_created", {"order_id": 1, "_event_id": retry}),
        ("outbound_order_created", {"order_id": 1, "_event_id": retry}),  # client retry
        ("stock_threshold_triggered", {"trigger_order_id": 1}),
    ])
    first = pipeline.weekly_office_program_performance_flow(week_start=monday, lookback_weeks=1)
    after_first = table_rows(engine, monday, programme)
    second = pipeline.weekly_office_program_performance_flow(week_start=monday, lookback_weeks=1)
    assert table_rows(engine, monday, programme) == after_first  # same ids, values and computed_at
    assert [(r["total_material_cost"], r["kits_delivered_count"], r["shortage_events_count"]) for r in after_first] == [
        (Decimal("123.45"), 1, 1)]
    assert first["events_deduplicated"] == 1 and second["rows_upserted"] == 0
    run = last_run(engine)
    assert run["status"] == "completed" and run["finished_at"] >= run["started_at"] and run["rows_computed"] == 1


def test_a_failed_load_changes_nothing_and_the_next_run_completes_it(pipeline, engine, week, monkeypatch):
    monday, programme = week
    insert_events(engine, monday, programme, [("inbound_order_created", {"order_id": 1, "total_cost_minor": 100})])
    pipeline.weekly_office_program_performance_flow(week_start=monday, lookback_weeks=1)
    before = table_rows(engine, monday, programme)
    insert_events(engine, monday, programme, [("inbound_order_created", {"order_id": 2, "total_cost_minor": 900})])

    monkeypatch.setenv("PIPELINE_FAULT_INJECTION", "load_after_upsert")
    with pytest.raises(RuntimeError, match="fault injection"):
        pipeline.weekly_office_program_performance_flow(week_start=monday, lookback_weeks=1)
    assert table_rows(engine, monday, programme) == before  # rolled back: the upsert left no trace
    failed = last_run(engine)
    assert (failed["status"], failed["phase"]) == ("failed", "load") and "fault injection" in failed["error_message"]

    monkeypatch.delenv("PIPELINE_FAULT_INJECTION")
    pipeline.weekly_office_program_performance_flow(week_start=monday, lookback_weeks=1)
    after = table_rows(engine, monday, programme)
    assert len(after) == 1 and after[0]["id"] == before[0]["id"]  # updated in place, no duplicate
    assert float(after[0]["total_material_cost"]) == 10.00


def test_optional_step_failure_does_not_stop_the_run(pipeline, engine, week, monkeypatch):
    monday, programme = week
    insert_events(engine, monday, programme, [("outbound_order_created", {"order_id": 1})])
    monkeypatch.setenv("PIPELINE_FAULT_INJECTION", "snapshot")
    result = pipeline.weekly_office_program_performance_flow(week_start=monday, lookback_weeks=1)
    assert result["status"] == "completed" and result["optional_steps"]["export_eval_snapshot"]["state"] == "FAILED"
    assert table_rows(engine, monday, programme)[0]["kits_delivered_count"] == 1


def test_a_second_run_while_one_is_running_is_refused(pipeline, engine, week):
    monday, _ = week
    run_id = pipeline.store.start_run(engine, "manual", monday, monday + timedelta(days=7))
    try:
        with pytest.raises(pipeline.store.RunAlreadyRunning):
            pipeline.weekly_office_program_performance_flow(week_start=monday, lookback_weeks=1)
    finally:
        pipeline.store.fail_run(engine, run_id, "test cleanup")
