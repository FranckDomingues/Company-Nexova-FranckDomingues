"""services/telemetry/analysis.py + GET /telemetry/report (task 10).

Pandas is an API dependency (services/api/pyproject.toml); it is imported only by the first report.
"""

import ast
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("pandas")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event as sa_event, insert, text  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.auth import get_current_user  # noqa: E402
from app.main import app  # noqa: E402
from app.telemetry import report as report_module  # noqa: E402
from app.telemetry.report import analysis_module, report_cache, report_engine, resolve_period  # noqa: E402
from app.telemetry.storage import telemetry_events  # noqa: E402

D = datetime(2026, 12, 10, tzinfo=UTC)
START, END = D, D + timedelta(days=3)  # [12-10, 12-13)


def at(day, hour, minute=0):
    return D + timedelta(days=day, hours=hour, minutes=minute)


ROWS = [
    # day 0 (2026-12-10)
    (at(0, 0), "backoffice", "page_viewed", "info", {"route_section": "products"}),
    (at(0, 1), "backoffice", "page_viewed", "info", {"route_section": "inbound_order"}),
    (at(0, 2), "backoffice", "page_load_measured", "info", {"route_section": "products", "load_ms": 300, "ttfb_ms": 20}),
    (at(0, 3), "backoffice", "page_load_measured", "info", {"route_section": "products", "load_ms": 500, "ttfb_ms": 40}),
    (at(0, 4), "backoffice", "frontend_error_captured", "error", {"error_name": "TypeError", "route_section": "products"}),
    (at(0, 5), "backoffice", "api_request_failed", "warn",
     {"route_template": "/inventory/products", "http_method": "GET", "failure_kind": "server_error", "duration_ms": 800}),
    (at(0, 6), "backoffice", "api_request_failed", "warn",
     {"route_template": "/inventory/products", "http_method": "GET", "failure_kind": "server_error", "duration_ms": 400}),
    (at(0, 7), "api", "server_error_raised", "error", {"route_template": "/inventory/products", "http_method": "GET"}),
    # day 1 (2026-12-11): 23:30 at -02:00 is 01:30 UTC on 12-12, so it belongs to day 2 once converted to UTC
    (at(1, 9), "backoffice", "inbound_order_created", "info", {"office": "valencia"}),
    (at(1, 10), "backoffice", "page_load_measured", "info", {"route_section": "outbound_order", "load_ms": 1000, "ttfb_ms": 100}),
    (at(1, 11), "backoffice", "page_load_measured", "info", {"route_section": None, "load_ms": 9999, "ttfb_ms": 1}),  # no section → dropped
    (at(1, 12), "backoffice", "api_request_failed", "warn", {"route_template": "/inventory/orders", "http_method": "POST"}),  # incomplete → dropped
    (datetime(2026, 12, 11, 23, 30, tzinfo=UTC) + timedelta(hours=2), "backoffice", "page_viewed", "info", {"route_section": "products"}),
    # boundaries: start is inclusive, end is exclusive; outside the window → never loaded
    (START, "backoffice", "session_ended", "info", {"route_section": "products"}),
    (END, "backoffice", "page_viewed", "info", {"route_section": "products"}),
    (START - timedelta(seconds=1), "backoffice", "page_viewed", "info", {"route_section": "products"}),
    # not in the approved catalogue (cannot be stored by the endpoint, but the SQL filter must ignore it anyway)
    (at(0, 8), "backoffice", "made_up_event", "info", {}),
]


@pytest.fixture
def engine():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with eng.begin() as conn:
        conn.execute(text("""CREATE TABLE telemetry_events (
            id CHAR(32) PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))), "timestamp" DATETIME NOT NULL,
            service TEXT NOT NULL, event_type TEXT NOT NULL, level TEXT NOT NULL DEFAULT 'info',
            value NUMERIC, message TEXT, tags JSON NOT NULL DEFAULT '{}')"""))
        conn.execute(insert(telemetry_events), [
            {"timestamp": ts, "service": svc, "event_type": et, "level": lvl, "value": None, "message": et, "tags": tags}
            for ts, svc, et, lvl, tags in ROWS])
    statements: list[str] = []
    sa_event.listen(eng, "before_cursor_execute", lambda *a: statements.append(a[2]))
    eng.statements = statements
    return eng


@pytest.fixture
def analysis():
    return analysis_module()


def test_events_per_day_counts_by_utc_day_and_type_inside_the_window(engine, analysis):
    result = analysis.events_per_day(engine, START, END)
    as_map = {(r["date"], r["event_type"]): r["events"] for r in result}
    assert as_map[("2026-12-10", "page_viewed")] == 2
    assert as_map[("2026-12-10", "session_ended")] == 1          # start is inclusive
    assert as_map[("2026-12-12", "page_viewed")] == 1            # converted to UTC before grouping
    assert ("2026-12-13", "page_viewed") not in as_map            # end is exclusive
    assert ("2026-12-09", "page_viewed") not in as_map            # before the window
    assert not any(r["event_type"] == "made_up_event" for r in result)
    assert sum(r["events"] for r in result) == 14  # 8 + 5 + the row at start_date


def test_error_rate_by_day_per_service(engine, analysis):
    rows = {(r["date"], r["service"]): r for r in analysis.error_rate_by_day(engine, START, END)}
    backoffice = rows[("2026-12-10", "backoffice")]
    assert (backoffice["events"], backoffice["errors"], backoffice["warnings"]) == (8, 1, 2)
    assert backoffice["error_rate"] == round(1 / 8, 4) and backoffice["warning_rate"] == 0.25
    assert rows[("2026-12-10", "api")] == {"date": "2026-12-10", "service": "api", "events": 1, "errors": 1,
                                           "warnings": 0, "error_rate": 1.0, "warning_rate": 0.0}
    assert rows[("2026-12-11", "backoffice")]["error_rate"] == 0.0


def test_api_failures_by_route_drops_incomplete_rows(engine, analysis):
    assert analysis.api_failures_by_route(engine, START, END) == [{
        "date": "2026-12-10", "http_method": "GET", "route_template": "/inventory/products", "failure_kind": "server_error",
        "failures": 2, "avg_duration_ms": 600.0, "max_duration_ms": 800}]


def test_page_load_by_section(engine, analysis):
    rows = {(r["date"], r["route_section"]): r for r in analysis.page_load_by_section(engine, START, END)}
    assert set(rows) == {("2026-12-10", "products"), ("2026-12-11", "outbound_order")}  # null section dropped
    assert rows[("2026-12-10", "products")] == {"date": "2026-12-10", "route_section": "products", "page_loads": 2,
                                                "avg_load_ms": 400.0, "max_load_ms": 500, "avg_ttfb_ms": 30.0}


def test_metrics_filter_type_and_period_in_sql_and_are_pure(engine, analysis):
    for name, metric in analysis.METRICS.items():
        engine.statements.clear()
        first = metric(engine, START, END)
        sql = " ".join(engine.statements)
        assert "event_type IN" in sql and "timestamp >=" in sql and "timestamp <" in sql, name
        assert metric(engine, START, END) == first, name           # same input → same output, no side effects
        json.dumps(first)                                          # JSON-serialisable list of dicts
        assert isinstance(first, list) and all(isinstance(row, dict) for row in first)


def test_empty_period_returns_empty_lists(engine, analysis):
    for metric in analysis.METRICS.values():
        assert metric(engine, D - timedelta(days=30), D - timedelta(days=20)) == []


def test_metric_functions_use_no_python_loops():
    source = Path(analysis_module().__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    names = {"events_per_day", "error_rate_by_day", "api_failures_by_route", "page_load_by_section", "_tag_columns", "_day"}
    loops = (ast.For, ast.While, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            assert not [n for n in ast.walk(node) if isinstance(n, loops)], node.name


def test_metric_functions_convert_timestamps_with_utc_before_grouping():
    source = Path(analysis_module().__file__).read_text(encoding="utf-8")
    assert 'pd.to_datetime(df["timestamp"], utc=True)' in source
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in analysis_module().METRICS:
            body = ast.get_source_segment(source, node)
            assert body.index("_day(df)") < body.index("groupby("), node.name


# --- endpoint ---------------------------------------------------------------------------------------------
@pytest.fixture
def client(engine):
    report_cache.invalidate()
    app.dependency_overrides[report_engine] = lambda: engine
    app.dependency_overrides[get_current_user] = lambda: {"id": 1, "user_uuid": "u", "role": "manager", "is_active": True}
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    report_cache.invalidate()


def test_report_structure_and_explicit_period(client):
    response = client.get("/telemetry/report", params={"start_date": "2026-12-10T00:00:00Z", "end_date": "2026-12-13T00:00:00Z"})
    assert response.status_code == 200
    body = response.json()
    assert body["period"] == {"from": "2026-12-10T00:00:00Z", "to": "2026-12-13T00:00:00Z"}
    assert set(body["metrics"]) == {"events_per_day", "error_rate_by_day", "api_failures_by_route", "page_load_by_section"}
    assert all(isinstance(rows, list) and rows for rows in body["metrics"].values())


def test_default_period_is_the_last_7_days_to_the_minute():
    now = datetime(2026, 12, 13, 10, 42, 37, 123456, tzinfo=UTC)
    start, end = resolve_period(None, None, now=now)
    assert end == datetime(2026, 12, 13, 10, 42, tzinfo=UTC) and end - start == timedelta(days=7)
    start, end = resolve_period(datetime(2026, 12, 1), None, now=now)  # naive input is read as UTC
    assert start == datetime(2026, 12, 1, tzinfo=UTC)


@pytest.mark.parametrize("params", [{"start_date": "2026-12-13T00:00:00Z", "end_date": "2026-12-10T00:00:00Z"},
                                    {"start_date": "2025-01-01T00:00:00Z", "end_date": "2026-12-10T00:00:00Z"},
                                    {"start_date": "yesterday"}])
def test_invalid_periods_are_422(client, params):
    assert client.get("/telemetry/report", params=params).status_code == 422


def test_report_is_cached_for_60_seconds(client, engine, monkeypatch):
    params = {"start_date": "2026-12-10T00:00:00Z", "end_date": "2026-12-13T00:00:00Z"}
    clock = [1000.0]
    monkeypatch.setattr(report_cache, "_clock", lambda: clock[0])
    engine.statements.clear()
    first = client.get("/telemetry/report", params=params).json()
    queries = len(engine.statements)
    assert queries == 4                                            # one SQL query per metric
    clock[0] += 59
    assert client.get("/telemetry/report", params=params).json() == first
    assert len(engine.statements) == queries                       # served from the cache: no new query
    client.get("/telemetry/report", params={**params, "end_date": "2026-12-12T00:00:00Z"})
    assert len(engine.statements) == queries * 2                   # another period is another cache key
    clock[0] += 2                                                  # 61 s after the first request: expired
    client.get("/telemetry/report", params=params)
    assert len(engine.statements) == queries * 3
    assert report_module.REPORT_TTL_SECONDS == 60


def test_report_requires_manager_or_admin(engine):
    app.dependency_overrides[report_engine] = lambda: engine
    try:
        with TestClient(app) as test_client:
            assert test_client.get("/telemetry/report").status_code == 401
            app.dependency_overrides[get_current_user] = lambda: {"id": 2, "user_uuid": "u", "role": "user", "is_active": True}
            assert test_client.get("/telemetry/report").status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_api_startup_does_not_import_pandas():
    """VPS RAM (957 MB): Pandas is loaded only by the first GET /telemetry/report, never at start-up."""
    import subprocess
    import sys
    code = ("import sys; import app.main; from fastapi.testclient import TestClient; "
            "TestClient(app.main.app).get('/health'); print('pandas' in sys.modules)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1],
                            env={**__import__("os").environ, "DATABASE_URL": ""}, timeout=120)
    assert result.stdout.strip().splitlines()[-1] == "False", result.stderr[-500:]
