"""Nightly telemetry job (ticket DEV-53): services/job_runner state machine and scripts/nightly_export.py.

SQLite stands in for PostgreSQL (job_runner's SQL is portable; the partial unique index that makes
'processing' a lock exists in both). The script runs as a real subprocess, like cron runs it; the pipeline
subprocess is replaced by a tiny command (NIGHTLY_PIPELINE_COMMAND) that counts its launches.
The same flows against PostgreSQL with the real pipeline: docs/evidence/ai-eng-cronjobs/.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts" / "nightly_export.py"
spec = importlib.util.spec_from_file_location("nexova_job_runner", REPO / "services" / "job_runner" / "__init__.py")
job_runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job_runner)

SCHEMA = [
    """CREATE TABLE job_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, job_name TEXT NOT NULL, target_date DATE NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
        started_at TIMESTAMP, finished_at TIMESTAMP, error_message TEXT, details TEXT,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CHECK ((status IN ('completed', 'failed')) = (finished_at IS NOT NULL)))""",
    "CREATE INDEX ix_job_runs_job_target_date ON job_runs (job_name, target_date)",
    "CREATE UNIQUE INDEX ux_job_runs_one_processing ON job_runs (job_name) WHERE status = 'processing'",
    """CREATE TABLE telemetry_events (id TEXT PRIMARY KEY, timestamp TIMESTAMP NOT NULL, service TEXT, event_type TEXT,
        level TEXT, value REAL, message TEXT, tags TEXT)""",
]
DAY = date(2026, 12, 12)


@pytest.fixture
def db(tmp_path):
    url = f"sqlite:///{tmp_path / 'nightly.db'}"
    engine = create_engine(url)
    with engine.begin() as conn:
        for statement in SCHEMA:
            conn.execute(text(statement))
        for i, (ts, event) in enumerate([
            (datetime(2026, 12, 11, 23, 59, 59, tzinfo=timezone.utc), "page_viewed"),        # the day before
            (datetime(2026, 12, 12, 0, 0, 0, tzinfo=timezone.utc), "inbound_order_created"),  # first second of the day
            (datetime(2026, 12, 12, 18, 30, 0, tzinfo=timezone.utc), "outbound_order_created"),
            (datetime(2026, 12, 13, 0, 0, 0, tzinfo=timezone.utc), "page_viewed"),           # the day after
        ]):
            conn.execute(text("INSERT INTO telemetry_events VALUES (:id, :ts, 'backoffice', :event, 'info', 1, 'm', :tags)"),
                         {"id": f"e{i}", "ts": ts, "event": event, "tags": json.dumps({"office": "valencia"})})
    return url, engine


def run_script(url: str, tmp_path: Path, pipeline: str = "ok", target: str | None = "2026-12-12", **env):
    counter = tmp_path / "pipeline_launches.txt"
    commands = {
        "ok": f"{sys.executable} -c \"open({str(counter)!r}, 'a').write('x'); print('pipeline ok')\"",
        "fail": f"{sys.executable} -c \"open({str(counter)!r}, 'a').write('x'); print('boom: pipeline failed'); raise SystemExit(1)\"",
    }
    environment = {"PATH": os.environ["PATH"], "DATABASE_URL": url, "NIGHTLY_EXPORT_DIR": str(tmp_path / "raw"),
                   "NIGHTLY_PIPELINE_COMMAND": commands[pipeline], **env}
    if target:
        environment["TARGET_DATE"] = target
    result = subprocess.run([sys.executable, str(SCRIPT)], env=environment, capture_output=True, text=True, timeout=60)
    launches = len(counter.read_text()) if counter.exists() else 0
    return result, launches


def runs(engine):
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text("SELECT * FROM job_runs ORDER BY id")).mappings()]


# ---------------------------------------------------------------- services/job_runner
def test_state_machine_pending_processing_completed(db):
    _, engine = db
    run_id = job_runner.create_run(engine, "nightly_export", DAY)
    assert job_runner.get_run(engine, run_id)["status"] == "pending"
    job_runner.start_run(engine, run_id)
    assert job_runner.has_processing_lock(engine, "nightly_export")
    assert not job_runner.has_completed_for_date(engine, "nightly_export", DAY)
    job_runner.finish_run(engine, run_id, {"csv_rows": 2})
    row = job_runner.get_run(engine, run_id)
    assert row["status"] == "completed" and row["started_at"] and row["finished_at"] and json.loads(row["details"]) == {"csv_rows": 2}
    assert not job_runner.has_processing_lock(engine, "nightly_export")
    assert job_runner.has_completed_for_date(engine, "nightly_export", DAY)
    assert not job_runner.has_completed_for_date(engine, "nightly_export", DAY + timedelta(days=1))  # per day


def test_processing_is_the_lock_only_one_run_can_hold_it(db):
    _, engine = db
    first, second = (job_runner.create_run(engine, "nightly_export", DAY) for _ in range(2))
    job_runner.start_run(engine, first)
    with pytest.raises(job_runner.LockHeld):
        job_runner.start_run(engine, second)
    other_job = job_runner.create_run(engine, "another_job", DAY)
    job_runner.start_run(engine, other_job)  # the lock is per job_name


def test_fail_run_releases_the_lock_and_keeps_the_error(db):
    _, engine = db
    run_id = job_runner.create_run(engine, "nightly_export", DAY)
    job_runner.start_run(engine, run_id)
    job_runner.fail_run(engine, run_id, "RuntimeError: boom")
    row = job_runner.get_run(engine, run_id)
    assert (row["status"], row["error_message"]) == ("failed", "RuntimeError: boom") and row["finished_at"]
    assert not job_runner.has_processing_lock(engine, "nightly_export")


def test_abandoned_processing_runs_are_closed(db):
    _, engine = db
    run_id = job_runner.create_run(engine, "nightly_export", DAY)
    job_runner.start_run(engine, run_id)
    assert job_runner.mark_stale_runs(engine, "nightly_export", timedelta(hours=6)) == 0
    future = datetime.now(timezone.utc) + timedelta(hours=7)
    assert job_runner.mark_stale_runs(engine, "nightly_export", timedelta(hours=6), now=future) == 1
    assert job_runner.get_run(engine, run_id)["status"] == "failed"


# ---------------------------------------------------------------- scripts/nightly_export.py
def test_success_exports_the_utc_day_runs_the_pipeline_and_completes(db, tmp_path):
    url, engine = db
    result, launches = run_script(url, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    with (tmp_path / "raw" / "telemetry_2026-12-12.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert [r["id"] for r in rows] == ["e1", "e2"]  # [00:00, 24:00) UTC of target_date only
    assert launches == 1
    [run] = runs(engine)
    assert (run["status"], str(run["target_date"])) == ("completed", "2026-12-12")
    assert json.loads(run["details"])["csv_rows"] == 2 and json.loads(run["details"])["pipeline_exit_code"] == 0


def test_second_run_for_the_same_day_changes_nothing(db, tmp_path):
    url, engine = db
    run_script(url, tmp_path)
    csv_path = tmp_path / "raw" / "telemetry_2026-12-12.csv"
    before = (csv_path.read_bytes(), csv_path.stat().st_mtime_ns)
    result, launches = run_script(url, tmp_path)
    assert result.returncode == 0
    assert "status=skipped_duplicate" in result.stdout
    assert (csv_path.read_bytes(), csv_path.stat().st_mtime_ns) == before  # CSV not rewritten
    assert launches == 1                                                     # pipeline not relaunched
    assert [r["status"] for r in runs(engine)] == ["completed"]             # no new row


def test_a_running_instance_makes_the_next_one_abort_silently(db, tmp_path):
    url, engine = db
    holder = job_runner.create_run(engine, "nightly_export", DAY)
    job_runner.start_run(engine, holder)  # another instance is processing
    result, launches = run_script(url, tmp_path)
    assert result.returncode == 0 and "status=skipped_locked" in result.stdout
    assert launches == 0 and not (tmp_path / "raw").exists()
    assert [r["status"] for r in runs(engine)] == ["processing"]  # untouched: it belongs to the other instance


def test_a_failing_pipeline_leaves_the_run_failed_never_processing(db, tmp_path):
    url, engine = db
    result, _ = run_script(url, tmp_path, pipeline="fail")
    assert result.returncode == 1
    [run] = runs(engine)
    assert run["status"] == "failed" and "pipeline exited with 1: boom: pipeline failed" in run["error_message"]
    assert "ERROR job=nightly_export target_date=2026-12-12 status=failed" in result.stdout
    retry, launches = run_script(url, tmp_path)  # a failed day is retried; the CSV already exists → kept
    assert retry.returncode == 0 and launches == 2
    assert [r["status"] for r in runs(engine)] == ["failed", "completed"]
    assert json.loads(runs(engine)[1]["details"])["csv_action"] == "kept_existing"


def test_an_unexpected_exception_is_logged_and_recorded_as_failed(db, tmp_path):
    url, engine = db
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE telemetry_events"))
    result, launches = run_script(url, tmp_path)
    assert result.returncode == 1 and launches == 0
    [run] = runs(engine)
    assert run["status"] == "failed" and "telemetry_events" in run["error_message"]
    assert "Traceback" in result.stdout  # the exception reaches the log


def test_target_date_defaults_to_yesterday_utc_and_rejects_bad_values(db, tmp_path):
    url, engine = db
    result, _ = run_script(url, tmp_path, target=None)
    yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
    assert f"target_date={yesterday}" in result.stdout
    assert str(runs(engine)[0]["target_date"]) == yesterday
    bad, _ = run_script(url, tmp_path, target="12/12/2026")
    assert bad.returncode == 2 and "status=failed invalid configuration" in bad.stdout


def test_every_log_line_has_timestamp_job_and_status(db, tmp_path):
    url, _ = db
    result, _ = run_script(url, tmp_path)
    lines = [l for l in result.stdout.splitlines() if " job=" in l]
    assert len(lines) >= 4
    pattern = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z (INFO|WARNING|ERROR) job=nightly_export target_date=2026-12-12 status=\w+ ")
    assert all(pattern.match(l) for l in lines), lines
    assert [re.search(r"status=(\w+)", l).group(1) for l in lines] == ["pending", "processing", "processing", "processing", "completed"]


def test_the_script_never_loads_fastapi():
    code = ("import runpy, sys; sys.argv = ['nightly_export.py']; "
            f"spec = runpy.run_path({str(SCRIPT)!r}, run_name='not_main'); "
            "print(sorted(m for m in ('fastapi', 'starlette', 'app', 'app.main', 'uvicorn') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60)
    assert out.stdout.strip() == "[]"
