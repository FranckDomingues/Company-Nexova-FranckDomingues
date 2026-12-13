"""services/reporting — the three business reporting endpoints (status, manual trigger, KPI rows).

The data/pipelines functions they import are replaced here by fakes that record their calls: these tests
check HTTP behaviour, roles, the BRIEFING §6 response contract and that services/ holds no ETL.
The real functions are exercised against PostgreSQL in test_pipeline_postgres_local.py.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app

REPO = Path(__file__).resolve().parents[3]
reporting = sys.modules["nexova_services_reporting"]

KPI_ROW = {"office": "valencia", "programme_id": "b2b-sales", "total_material_cost": 1240.50,
           "kits_delivered_count": 18, "shortage_events_count": 1, "cost_variance_events_count": 0, "currency": "EUR"}
RUN = {"run_id": "6f1c1c5e-1b7a-4d55-9d43-111111111111", "pipeline_name": "weekly_office_program_performance",
       "status": "completed", "phase": "done", "trigger": "scheduled",
       "started_at": datetime(2026, 12, 14, 5, 0, tzinfo=timezone.utc),
       "finished_at": datetime(2026, 12, 14, 5, 0, 3, tzinfo=timezone.utc),
       "window_start": date(2026, 11, 30), "window_end": date(2026, 12, 14), "events_extracted": 33,
       "events_deduplicated": 1, "events_rejected": 0, "rows_computed": 7, "rows_upserted": 7, "rows_removed": 0,
       "source_max_timestamp": datetime(2026, 12, 13, 4, 24, tzinfo=timezone.utc),
       "reconciliation": {"status": "ok"}, "optional_steps": {"export_eval_snapshot": {"state": "COMPLETED"}},
       "error_message": None}


class FakeQueries:
    def __init__(self, run=RUN):
        self.calls, self.run = [], run

    def get_weekly_performance(self, engine, week_start=None):
        self.calls.append(("kpis", week_start))
        return {"week_start": week_start or date(2026, 7, 13), "entries": [KPI_ROW]}

    def get_latest_run(self, engine):
        self.calls.append(("latest",))
        return self.run


class RunAlreadyRunning(RuntimeError):
    def __init__(self, run_id):
        super().__init__(run_id)
        self.run_id = run_id


class FakeTriggers:
    RunAlreadyRunning = RunAlreadyRunning

    def __init__(self, busy=False):
        self.calls, self.busy, self.unavailable = [], busy, False

    def trigger_manual_run(self, engine, requested_by, week_start=None, lookback_weeks=2):
        self.calls.append((requested_by, week_start, lookback_weeks))
        if self.unavailable:  # triggers.PipelineUnavailable is an OSError: no Prefect interpreter
            raise OSError("Prefect is not installed in this environment; set PIPELINE_PYTHON")
        if self.busy:
            raise RunAlreadyRunning("5d2e0000-0000-4000-8000-000000000000")
        return "9a8b7c6d-0000-4000-8000-000000000001"


@pytest.fixture
def client(monkeypatch):
    fakes = {"queries": FakeQueries(), "triggers": FakeTriggers()}
    monkeypatch.setattr(reporting, "pipelines_module", lambda name: fakes[name])
    app.dependency_overrides[reporting.reporting_engine] = lambda: object()
    app.dependency_overrides[get_current_user] = lambda: {"id": 1, "role": "manager", "user_uuid": "u-1234"}
    with TestClient(app) as test_client:
        test_client.fakes = fakes
        yield test_client
    app.dependency_overrides.clear()


def as_role(role):
    app.dependency_overrides[get_current_user] = lambda: {"id": 2, "role": role, "user_uuid": "u-5678"}


def test_kpi_rows_follow_the_briefing_contract(client):
    response = client.get("/reporting/weekly-office-program-performance")
    assert response.status_code == 200
    assert response.json() == {"week_start": "2026-07-13", "entries": [KPI_ROW]}
    assert client.fakes["queries"].calls == [("kpis", None)]


def test_kpi_rows_for_a_given_week(client):
    assert client.get("/reporting/weekly-office-program-performance?week_start=2026-12-07").status_code == 200
    assert client.fakes["queries"].calls == [("kpis", date(2026, 12, 7))]


def test_week_start_must_be_a_monday(client):
    response = client.get("/reporting/weekly-office-program-performance?week_start=2026-12-09")
    assert response.status_code == 422 and client.fakes["queries"].calls == []


def test_latest_run_metadata(client):
    body = client.get("/reporting/pipeline-runs/latest").json()
    assert {k: body[k] for k in ("status", "started_at", "finished_at", "rows_upserted", "events_extracted")} == {
        "status": "completed", "started_at": "2026-12-14T05:00:00Z", "finished_at": "2026-12-14T05:00:03Z",
        "rows_upserted": 7, "events_extracted": 33}


def test_latest_run_is_404_when_the_pipeline_never_ran(client):
    client.fakes["queries"].run = None
    assert client.get("/reporting/pipeline-runs/latest").status_code == 404


def test_manual_trigger_returns_202_with_the_run_id_and_records_who_asked(client):
    response = client.post("/reporting/pipeline-runs", json={"week_start": "2026-12-07", "lookback_weeks": 1})
    assert response.status_code == 202
    assert response.json() == {"run_id": "9a8b7c6d-0000-4000-8000-000000000001", "status": "running"}
    assert client.fakes["triggers"].calls == [("u-1234", date(2026, 12, 7), 1)]  # user_uuid, never an email


def test_manual_trigger_without_body_uses_the_defaults(client):
    assert client.post("/reporting/pipeline-runs").status_code == 202
    assert client.fakes["triggers"].calls == [("u-1234", None, 2)]


def test_manual_trigger_while_a_run_is_in_progress_is_409(client):
    client.fakes["triggers"].busy = True
    response = client.post("/reporting/pipeline-runs")
    assert response.status_code == 409
    assert response.json()["detail"]["run_id"] == "5d2e0000-0000-4000-8000-000000000000"


def test_manual_trigger_without_a_pipeline_environment_is_503(client):
    client.fakes["triggers"].unavailable = True
    assert client.post("/reporting/pipeline-runs").status_code == 503


@pytest.mark.parametrize("method, path", [
    ("get", "/reporting/weekly-office-program-performance"),
    ("get", "/reporting/pipeline-runs/latest"),
    ("post", "/reporting/pipeline-runs"),
])
def test_only_managers_and_admins(client, method, path):
    as_role("user")
    assert getattr(client, method)(path).status_code == 403
    app.dependency_overrides.pop(get_current_user)
    assert getattr(client, method)(path).status_code == 401
    as_role("admin")
    assert getattr(client, method)(path).status_code in (200, 202)


def test_endpoints_import_their_functions_from_data_pipelines():
    assert reporting.PIPELINES_DIR == REPO / "data" / "pipelines"
    for name, functions in {"queries": ["get_weekly_performance", "get_latest_run"],
                            "triggers": ["trigger_manual_run"]}.items():
        source = (REPO / "data" / "pipelines" / f"{name}.py").read_text(encoding="utf-8")
        assert all(f"def {function}(" in source for function in functions)
    router_source = (REPO / "services" / "reporting" / "router.py").read_text(encoding="utf-8")
    for etl in ("import pandas", "from prefect", "import prefect", "INSERT", "groupby", "telemetry_events"):
        assert etl not in router_source, etl


def test_api_startup_imports_neither_prefect_nor_pandas():
    code = ("import sys; import app.main; "
            "print(sorted(m for m in ('pandas', 'prefect') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO / "services" / "api", capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "DATABASE_URL": "", "JWT_SECRET_KEY": "x" * 40}, check=True)
    assert out.stdout.strip() == "[]"


def test_without_data_pipelines_the_endpoints_answer_503(monkeypatch, tmp_path):
    """The production API image ships neither data/ nor Prefect (task 12 decision): 503, not a 500."""
    as_role("manager")
    app.dependency_overrides[reporting.reporting_engine] = lambda: object()
    monkeypatch.setattr(reporting, "PIPELINES_DIR", tmp_path)
    monkeypatch.setattr(reporting, "_modules", {})
    try:
        client = TestClient(app)
        assert client.get("/reporting/pipeline-runs/latest").status_code == 503
        assert client.get("/reporting/weekly-office-program-performance").status_code == 503
        assert client.post("/reporting/pipeline-runs").status_code == 503
    finally:
        app.dependency_overrides.clear()


def test_api_starts_without_services_reporting(tmp_path):
    """Image built from deploy/Dockerfile.api, which does not copy services/reporting/: the API still starts."""
    import shutil
    api = tmp_path / "services" / "api"
    shutil.copytree(REPO / "services" / "api" / "app", api / "app")  # what deploy/Dockerfile.api copies, minus
    (tmp_path / "scripts").mkdir()                                     # services/reporting and data/
    shutil.copy(REPO / "scripts" / "analyze.py", tmp_path / "scripts" / "analyze.py")
    shutil.copytree(REPO / "services" / "telemetry", tmp_path / "services" / "telemetry")
    code = "import app.main as m; print(sorted(p for p in m.app.openapi()['paths'] if p.startswith('/reporting')))"
    out = subprocess.run([sys.executable, "-c", code], cwd=api, capture_output=True, text=True,
                         env={"PATH": "/usr/bin:/bin", "DATABASE_URL": "", "JWT_SECRET_KEY": "x" * 40}, check=True)
    assert out.stdout.strip() == "[]"
