#!/usr/bin/env python3
"""Nightly telemetry job (ticket DEV-53) — a standalone process, never inside the FastAPI server.

For target_date (env TARGET_DATE=YYYY-MM-DD, default: yesterday in UTC):
  1. exports the telemetry_events rows of that UTC day to data/raw/telemetry_<target_date>.csv, only if the
     file does not exist yet (backup / audit snapshot: the pipeline reads the database, never this file);
  2. runs the business performance pipeline of Hito 6 as a subprocess for the ISO week of target_date
     (data/pipelines/pipeline.py --week-start <Monday> --lookback-weeks 1 --trigger scheduled), which logs
     its own phases in reporting.pipeline_runs;
  3. records the execution in public.job_runs: pending → processing → completed | failed (services/job_runner).

Lock: the 'processing' state itself (job_runner). If another nightly_export is processing, this instance
aborts silently (exit 0). Idempotency: if nightly_export already completed for target_date, nothing is
exported or launched again (exit 0).

    python scripts/nightly_export.py                         # yesterday (UTC)
    TARGET_DATE=2026-12-12 python scripts/nightly_export.py  # any day, without touching the code

Environment: DATABASE_URL (or NIGHTLY_DATABASE_URL); optional NIGHTLY_ENV_FILE (KEY=VALUE file read for keys
not already set, e.g. services/api/.env), PIPELINE_PYTHON (interpreter of the pipeline environment, default:
this one), NIGHTLY_EXPORT_DIR (default data/raw), NIGHTLY_PIPELINE_TIMEOUT (s, default 1800),
NIGHTLY_STALE_HOURS (default 6), NIGHTLY_PIPELINE_PREFECT=1 (run the pipeline with Prefect;
default: --no-prefect), NIGHTLY_PIPELINE_COMMAND (test hook: replaces the pipeline command).
Exit codes: 0 completed or skipped · 1 failed · 2 bad configuration.
Trigger: cron "15 2 * * *" (UTC) — see scripts/cron/nightly_export.crontab.
"""

from __future__ import annotations

import csv
import json
import logging
import os
import shlex
import signal
import subprocess
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "services"))

import job_runner  # noqa: E402  (services/job_runner: SQLAlchemy only, no FastAPI)
from sqlalchemy import text  # noqa: E402

JOB_NAME = "nightly_export"
PIPELINE_STOP_GRACE = 30  # seconds the pipeline gets to close its own run after SIGTERM
CSV_COLUMNS = ["id", "timestamp", "service", "event_type", "level", "value", "message", "tags"]


class JobLog(logging.LoggerAdapter):
    """Every line carries the job name, the target date and the resulting status."""

    def process(self, msg, kwargs):
        status = kwargs.pop("status", self.extra.get("status", "-"))
        return f"job={JOB_NAME} target_date={self.extra['target_date']} status={status} {msg}", kwargs


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, force=True,
                        format="%(asctime)s.%(msecs)03dZ %(levelname)s %(message)s", datefmt="%Y-%m-%dT%H:%M:%S")
    logging.Formatter.converter = __import__("time").gmtime  # timestamps in UTC, like target_date


def load_env_file() -> None:
    path = os.environ.get("NIGHTLY_ENV_FILE")
    if not path:
        return
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def resolve_target_date(now: datetime | None = None) -> date:
    """TARGET_DATE=YYYY-MM-DD, or yesterday in UTC."""
    raw = os.environ.get("TARGET_DATE", "").strip()
    if raw:
        return date.fromisoformat(raw)
    return (now or datetime.now(timezone.utc)).date() - timedelta(days=1)


def export_csv(engine, target_date: date, out_dir: Path) -> dict:
    """telemetry_events of the UTC day → telemetry_<date>.csv, written atomically, only if it is missing."""
    path = out_dir / f"telemetry_{target_date.isoformat()}.csv"
    if path.exists():
        return {"csv": str(path), "csv_action": "kept_existing"}
    start = datetime.combine(target_date, time.min, tzinfo=timezone.utc)
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, timestamp, service, event_type, level, value, message, tags FROM telemetry_events "
            "WHERE timestamp >= :start AND timestamp < :end ORDER BY timestamp, id"),
            {"start": start, "end": start + timedelta(days=1)}).all()
    out_dir.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".csv.partial")
    with partial.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_COLUMNS)
        for row in rows:
            values = list(row)
            values[1] = values[1].isoformat() if hasattr(values[1], "isoformat") else values[1]
            values[7] = values[7] if isinstance(values[7], str) else json.dumps(values[7], ensure_ascii=False, sort_keys=True)
            writer.writerow(values)
    os.replace(partial, path)  # a crash mid-write never leaves a truncated telemetry_<date>.csv behind
    return {"csv": str(path), "csv_action": "exported", "csv_rows": len(rows)}


def pipeline_command(target_date: date) -> list[str]:
    override = os.environ.get("NIGHTLY_PIPELINE_COMMAND")
    if override:
        return shlex.split(override)
    monday = target_date - timedelta(days=target_date.weekday())
    python = os.environ.get("PIPELINE_PYTHON") or sys.executable
    command = [python, str(REPO / "data" / "pipelines" / "pipeline.py"), "--week-start", monday.isoformat(),
               "--lookback-weeks", "1", "--trigger", "scheduled"]
    # Default --no-prefect: a cron-launched run has no Prefect server to report to, and on the VPS the Prefect
    # import alone would cost more RAM than the whole run. NIGHTLY_PIPELINE_PREFECT=1 keeps Prefect.
    if os.environ.get("NIGHTLY_PIPELINE_PREFECT") != "1":
        command.append("--no-prefect")
    return command


def run_pipeline(target_date: date) -> dict:
    """Run the pipeline and wait. If this job is stopped meanwhile (SIGTERM, timeout), the pipeline gets
    SIGTERM first — so it can record its own run as failed in reporting.pipeline_runs — and SIGKILL only if
    it does not exit within PIPELINE_STOP_GRACE seconds."""
    command = pipeline_command(target_date)
    timeout = int(os.environ.get("NIGHTLY_PIPELINE_TIMEOUT", "1800"))
    process = subprocess.Popen(command, cwd=REPO, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except BaseException:
        process.terminate()
        try:
            process.communicate(timeout=PIPELINE_STOP_GRACE)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
        raise
    details = {"pipeline_exit_code": process.returncode, "pipeline_command": " ".join(command[1:])}
    if process.returncode != 0:
        tail = (stdout.strip().splitlines() or [""])[-1] or (stderr.strip().splitlines() or [""])[-1]
        raise RuntimeError(f"pipeline exited with {process.returncode}: {tail[:500]}")
    details["pipeline_last_line"] = (stdout.strip().splitlines() or [""])[-1][:500]
    return details


def _terminate(signum, _frame):
    raise SystemExit(128 + signum)  # SIGTERM → unwinds through `finally`, so the row becomes 'failed'


def main() -> int:
    configure_logging()
    signal.signal(signal.SIGTERM, _terminate)
    try:
        load_env_file()
        target_date = resolve_target_date()
    except (ValueError, OSError) as exc:
        logging.error("job=%s target_date=? status=failed invalid configuration: %s", JOB_NAME, exc)
        return 2
    log = JobLog(logging.getLogger("nightly_export"), {"target_date": target_date.isoformat()})
    url = os.environ.get("NIGHTLY_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        log.error("DATABASE_URL (or NIGHTLY_DATABASE_URL) is not set", status="failed")
        return 2
    engine = job_runner.make_engine(url)

    stale = job_runner.mark_stale_runs(engine, JOB_NAME, timedelta(hours=float(os.environ.get("NIGHTLY_STALE_HOURS", "6"))))
    if stale:
        log.warning("closed %d abandoned processing run(s) as failed", stale, status="failed")
    if job_runner.has_processing_lock(engine, JOB_NAME):
        log.info("another nightly_export is processing: this instance aborts (lock held)", status="skipped_locked")
        return 0
    if job_runner.has_completed_for_date(engine, JOB_NAME, target_date):
        log.info("already completed for this target_date: no export, no pipeline (duplicate)", status="skipped_duplicate")
        return 0

    run_id = job_runner.create_run(engine, JOB_NAME, target_date)
    log.info("run %d registered", run_id, status="pending")
    try:
        job_runner.start_run(engine, run_id)
    except job_runner.LockHeld:
        # Lost the race against an instance that started at the same moment: record the cancellation.
        job_runner.fail_run(engine, run_id, "cancelled: another nightly_export took the processing lock first")
        log.info("run %d cancelled: another instance took the lock first", run_id, status="skipped_locked")
        return 0
    log.info("run %d started", run_id, status="processing")

    details: dict = {}
    finished = False
    try:
        details.update(export_csv(engine, target_date, Path(os.environ.get("NIGHTLY_EXPORT_DIR") or REPO / "data" / "raw")))
        log.info("csv %s (%s)", details["csv"], details["csv_action"], status="processing")
        details.update(run_pipeline(target_date))
        log.info("pipeline finished (exit 0)", status="processing")
        job_runner.finish_run(engine, run_id, details)
        finished = True
        log.info("run %d completed", run_id, status="completed")
        return 0
    except BaseException as exc:  # noqa: BLE001 — every failure (also SIGTERM/Ctrl-C) must close the row
        error = f"{exc.__class__.__name__}: {exc}"
        log.error("run %d failed: %s", run_id, error, status="failed", exc_info=not isinstance(exc, SystemExit))
        job_runner.fail_run(engine, run_id, error, details or None)
        finished = True
        if isinstance(exc, (SystemExit, KeyboardInterrupt)):
            raise
        return 1
    finally:
        if not finished:  # defensive: an exit path that skipped both branches still releases the lock
            job_runner.fail_run(engine, run_id, "interrupted before completing", details or None)


if __name__ == "__main__":
    sys.exit(main())
