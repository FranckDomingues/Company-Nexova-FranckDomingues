"""The subflows of the business performance pipeline run on their own (Hito 6, Parte 3).

`transform_weekly_office_program_kpis` is called directly — not through the main flow — with in-memory
telemetry rows; Prefect runs it on a throwaway local test server (prefect_test_harness). No Supabase, no API.
The extract and load subflows need PostgreSQL: they are run on their own against a local database in
docs/evidence/ai-eng-milestone-data-pipeline-enhancement/subflows-standalone.txt.
"""

from __future__ import annotations

import inspect
from datetime import date
from decimal import Decimal

import pytest
from prefect.testing.utilities import prefect_test_harness

from test_pipeline import WINDOW, events, inbound_order_created, outbound_order_created, pipeline

SUBFLOWS = ["extract_weekly_performance_sources", "transform_weekly_office_program_kpis",
            "load_weekly_office_program_performance", "export_weekly_performance_snapshot"]


@pytest.fixture(scope="module", autouse=True)
def prefect_server():
    with prefect_test_harness(server_startup_timeout=60):
        yield


def test_transform_subflow_runs_alone_and_returns_its_rows_and_stats():
    result = pipeline.transform_weekly_office_program_kpis(
        events(inbound_order_created(301, 40, 1250), outbound_order_created(877, 3)), *WINDOW)
    assert result["rows"] == [{"office": "valencia", "programme_id": "ventas-b2b", "week_start": date(2026, 12, 7),
                               "total_material_cost": Decimal("500.00"), "kits_delivered_count": 1,
                               "shortage_events_count": 0, "cost_variance_events_count": 0, "currency": "EUR"}]
    assert result["stats"].events_in == 2 and result["stats"].events_rejected == 0


def test_main_flow_coordinates_subflows_with_explicit_inputs():
    """The main flow calls the four subflows; each one is a Prefect flow whose inputs are its parameters."""
    source = inspect.getsource(pipeline.weekly_office_program_performance_flow.fn)
    for name in SUBFLOWS[:3]:
        assert f"{name}(" in source, name
        assert hasattr(getattr(pipeline, name), "fn"), f"{name} is not a @flow"
    assert "export_weekly_performance_snapshot(rows, run_id, fault, return_state=True)" in source
    assert "kpis." not in source and "store.load_weekly_rows" not in source  # no stage logic in the main flow
