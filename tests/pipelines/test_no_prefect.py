"""--no-prefect mode (task 14: the nightly cron job on the VPS runs the pipeline without Prefect).

The stand-ins of data/pipelines/no_prefect.py keep the semantics the pipeline relies on (retries, retry
condition, return_state), and with PIPELINE_NO_PREFECT=1 the pipeline computes the same rows as with Prefect
without ever importing it. No database, no Prefect server.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "data" / "pipelines"))

import no_prefect  # noqa: E402


class Transient(Exception):
    pass


class Permanent(Exception):
    pass


def flaky(failures: int, exc=Transient):
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        if calls["n"] <= failures:
            raise exc("boom")
        return "ok"

    return fn, calls


def test_task_retries_until_success_with_the_configured_delays(monkeypatch):
    slept = []
    monkeypatch.setattr(no_prefect.time, "sleep", slept.append)
    fn, calls = flaky(2)
    assert no_prefect.task(retries=3, retry_delay_seconds=[10, 30, 90])(fn)() == "ok"
    assert calls["n"] == 3 and slept == [10, 30]


def test_task_gives_up_after_its_retries_and_raises_the_last_error(monkeypatch):
    monkeypatch.setattr(no_prefect.time, "sleep", lambda _s: None)
    fn, calls = flaky(5)
    with pytest.raises(Transient):
        no_prefect.task(retries=2, retry_delay_seconds=60)(fn)()
    assert calls["n"] == 3


def test_retry_condition_stops_retries_for_decisions(monkeypatch):
    """Like retry_unless_already_running: an error the condition rejects is raised at once."""
    monkeypatch.setattr(no_prefect.time, "sleep", lambda _s: pytest.fail("must not wait"))
    fn, calls = flaky(5, Permanent)
    condition = lambda _task, _run, state: not isinstance(state.result(raise_on_failure=False), Permanent)  # noqa: E731
    with pytest.raises(Permanent):
        no_prefect.task(retries=3, retry_delay_seconds=10, retry_condition_fn=condition)(fn)()
    assert calls["n"] == 1


def test_return_state_reports_failure_instead_of_raising():
    fn, _ = flaky(1)
    state = no_prefect.flow(name="optional")(fn)(return_state=True)
    assert not state.is_completed() and state.type.value == "FAILED" and state.message == "Transient: boom"
    ok = no_prefect.flow(lambda: 7)(return_state=True)
    assert ok.is_completed() and ok.result() == 7 and ok.message is None


def test_sigterm_systemexit_is_not_swallowed_nor_retried():
    def stopped():
        raise SystemExit(143)

    with pytest.raises(SystemExit):
        no_prefect.task(retries=3, retry_delay_seconds=0)(stopped)(return_state=True)


def test_pipeline_without_prefect_computes_the_same_rows_and_never_imports_prefect():
    """Same transform subflow as test_subflows.py, in a fresh interpreter with PIPELINE_NO_PREFECT=1."""
    script = f"""
import json, sys
sys.path.insert(0, {str(REPO / 'tests' / 'pipelines')!r})
from test_pipeline import WINDOW, events, inbound_order_created, outbound_order_created, pipeline
result = pipeline.transform_weekly_office_program_kpis(
    events(inbound_order_created(301, 40, 1250), outbound_order_created(877, 3)), *WINDOW)
print(json.dumps({{"no_prefect": pipeline.NO_PREFECT, "rows": result["rows"],
                  "prefect_loaded": any(m == "prefect" or m.startswith("prefect.") for m in sys.modules)}}, default=str))
"""
    env = {**os.environ, "PIPELINE_NO_PREFECT": "1"}
    out = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    payload = json.loads(out.stdout.strip().splitlines()[-1])
    assert payload["no_prefect"] is True and payload["prefect_loaded"] is False
    assert payload["rows"] == [{"office": "valencia", "programme_id": "ventas-b2b", "week_start": "2026-12-07",
                                "total_material_cost": "500.00", "kits_delivered_count": 1,
                                "shortage_events_count": 0, "cost_variance_events_count": 0, "currency": "EUR"}]


def test_serve_is_refused_without_prefect():
    env = {**os.environ, "PIPELINE_NO_PREFECT": "1"}
    out = subprocess.run([sys.executable, str(REPO / "data" / "pipelines" / "pipeline.py"), "--serve", "--no-prefect"],
                         env=env, capture_output=True, text=True, timeout=60)
    assert out.returncode == 2 and "--serve needs Prefect" in out.stderr
