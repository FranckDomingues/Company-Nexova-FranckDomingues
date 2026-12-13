"""Manual trigger behind POST /reporting/pipeline-runs: register the run, then start the flow out of process.

The 'running' row is inserted synchronously (so a concurrent trigger gets RunAlreadyRunning → 409 at once),
then data/pipelines/pipeline.py runs as a separate process with --run-id. The API process never imports
Prefect or Pandas and returns immediately; the pipeline's memory is released when that process exits.
PIPELINE_PYTHON selects the interpreter of the pipeline environment (default: the API's own).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

from sqlalchemy.engine import Engine

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:  # loaded by file path from services/reporting/
    sys.path.insert(0, _HERE)
from reporting_store import RunAlreadyRunning, fail_run, resolve_window, start_run  # noqa: E402,F401

PIPELINE_PATH = Path(__file__).resolve().parent / "pipeline.py"


class PipelineUnavailable(OSError):
    """No interpreter with Prefect to run the flow (the API image does not ship it): 503, no run row."""


def pipeline_python() -> str:
    configured = os.environ.get("PIPELINE_PYTHON", "").strip()
    if configured:
        return configured
    if importlib.util.find_spec("prefect") is None:
        raise PipelineUnavailable("Prefect is not installed in this environment; set PIPELINE_PYTHON")
    return sys.executable


def trigger_manual_run(engine: Engine, requested_by: str, week_start: date | None = None,
                       lookback_weeks: int = 2) -> str:
    """Start a manual run and return its run_id. Raises RunAlreadyRunning if one is in progress."""
    python = pipeline_python()  # before registering anything: an unavailable worker leaves no phantom run
    window_start, window_end = resolve_window(week_start, lookback_weeks, "manual")
    run_id = start_run(engine, "manual", window_start, window_end, requested_by=requested_by)
    log_dir = Path(os.environ.get("PIPELINE_LOG_DIR", "/tmp"))
    try:
        with open(log_dir / f"pipeline-run-{run_id}.log", "ab") as log:
            subprocess.Popen(
                [python, str(PIPELINE_PATH), "--run-id", run_id],
                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                cwd=str(PIPELINE_PATH.parents[2]), start_new_session=True,
            )
    except OSError as exc:
        fail_run(engine, run_id, f"could not start the pipeline process: {exc.__class__.__name__}")
        raise
    return run_id
