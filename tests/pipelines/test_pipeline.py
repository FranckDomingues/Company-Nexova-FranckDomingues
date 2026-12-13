"""Unit tests of the transformation tasks of the business performance pipeline (Hito 6, Parte 3).

"Reporte Semanal de Desempeño por Oficina y Programa" — the four KPIs of the data-pipelines BRIEFING §2/§4:
  Costo de material por oficina/programa → compute_total_material_cost        (Σ total_cost_minor / 100 of inbound_order_created)
  Kits entregados                         → compute_kits_delivered_count       (count of outbound_order_created)
  Frecuencia de escasez                   → compute_shortage_events_count      (count of stock_threshold_triggered)
  Frecuencia de variación de costo        → compute_cost_variance_events_count (count of kit_cost_variance_detected)

Isolation: every task is called through `.fn` (its plain function), so no Prefect server, no database and no
API is involved. The fixtures are in-memory rows of `telemetry_events` exactly as the API stores them:
`tags` = the event's `properties` (the examples of docs/telemetry/event-schemas.json) + `_envelope`.

Run from the repository root, in the pipeline environment (data/pipelines/requirements-dev.txt):
    python -m pytest tests/pipelines/test_pipeline.py
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[2]


def _load_pipeline():
    spec = importlib.util.spec_from_file_location("nexova_business_pipeline", REPO / "data" / "pipelines" / "pipeline.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)  # imports Prefect, Pandas and SQLAlchemy; opens no connection
    return module


pipeline = _load_pipeline()
WINDOW = (date(2026, 12, 7), date(2026, 12, 14))
CURRENCY = {"valencia": "EUR", "miami": "USD"}


# ---------------------------------------------------------------- BRIEFING-shaped telemetry fixtures
def telemetry_row(event_type: str, properties: dict, timestamp: str = "2026-12-09T10:15:30Z",
                  event_id: str | None = None) -> dict:
    """One public.telemetry_events row as storage.to_row writes it."""
    envelope = {"eventId": event_id or str(uuid4()), "sessionId": str(uuid4()), "userId": str(uuid4()),
                "schemaVersion": "1.0.0", "requestId": str(uuid4()), "source": "backoffice_web",
                "environment": "test", "appVersion": "test"}
    return {"id": str(uuid4()), "timestamp": pd.Timestamp(timestamp), "event_type": event_type,
            "tags": {**properties, "_envelope": envelope}}


def inbound_order_created(order_id: int, quantity: int, unit_cost_minor: int, office: str = "valencia",
                          programme_id: str | None = "ventas-b2b", **kw) -> dict:
    return telemetry_row("inbound_order_created", {
        "office": office, "product_id": 12, "product_category": "certification", "programme_id": programme_id,
        "quantity": quantity, "currency": CURRENCY[office], "order_id": order_id, "supplier_id": 4,
        "unit_cost_minor": unit_cost_minor, "total_cost_minor": quantity * unit_cost_minor, "stock_after": 58}, **kw)


def outbound_order_created(order_id: int, quantity: int, office: str = "valencia",
                           programme_id: str = "ventas-b2b", **kw) -> dict:
    return telemetry_row("outbound_order_created", {
        "office": office, "product_id": 12, "product_category": "certification", "programme_id": programme_id,
        "quantity": quantity, "currency": CURRENCY[office], "order_id": order_id, "recipient_type": "candidate",
        "exit_type": "allocation", "stock_after": 6}, **kw)


def stock_threshold_triggered(trigger_order_id: int, office: str = "valencia", programme_id: str = "ventas-b2b",
                              **kw) -> dict:
    return telemetry_row("stock_threshold_triggered", {
        "office": office, "product_id": 12, "product_category": "certification", "programme_id": programme_id,
        "quantity": 3, "currency": CURRENCY[office], "trigger_reason": "outbound_order",
        "trigger_order_id": trigger_order_id, "stock_before": 7, "stock_after": 4, "threshold": 5,
        "is_depleted": False}, **kw)


def kit_cost_variance_detected(order_id: int, office: str = "valencia", programme_id: str = "ventas-b2b", **kw) -> dict:
    return telemetry_row("kit_cost_variance_detected", {
        "office": office, "product_id": 12, "product_category": "certification", "programme_id": programme_id,
        "quantity": 40, "currency": CURRENCY[office], "order_id": order_id, "supplier_id": 4,
        "unit_cost_minor": 1450, "baseline_unit_cost_minor": 1250, "baseline_sample_size": 5,
        "variance_pct": 16.0, "threshold_pct": 10, "direction": "increase"}, **kw)


def events(*rows: dict) -> pd.DataFrame:
    return pd.DataFrame(list(rows), columns=["id", "timestamp", "event_type", "tags"])


def prepared(*rows: dict) -> pd.DataFrame:
    valid, _stats = pipeline.prepare_weekly_source_events.fn(events(*rows), *WINDOW)
    return valid


def by_key(frame: pd.DataFrame, column: str) -> dict:
    return {(r["office"], r["programme_id"], r["week_start"]): r[column] for r in frame.to_dict(orient="records")}


VALENCIA_B2B = ("valencia", "ventas-b2b", date(2026, 12, 7))
MIAMI_B2B = ("miami", "ventas-b2b", date(2026, 12, 7))


# ---------------------------------------------------------------- KPI: Costo de material por oficina/programa
def test_total_material_cost_matches_the_briefing_definition_computed_by_hand():
    """Hand calculation (BRIEFING §4: Σ costs of the week's inbound_order_created, in the office currency):
    Valencia / ventas-b2b, week of Mon 2026-12-07:  40 × 12.50 € + 10 × 8.75 € = 500.00 + 87.50 = 587.50 EUR
    Miami    / ventas-b2b, same week:                5 × 99.99 $                =                499.95 USD
    The client retry of order 301 (same eventId) and the cost variance alert are not material bought."""
    retry_id = str(uuid4())
    valid = prepared(
        inbound_order_created(301, quantity=40, unit_cost_minor=1250, event_id=retry_id),
        inbound_order_created(301, quantity=40, unit_cost_minor=1250, event_id=retry_id),  # retry → once
        inbound_order_created(302, quantity=10, unit_cost_minor=875),
        inbound_order_created(501, quantity=5, unit_cost_minor=9999, office="miami"),
        kit_cost_variance_detected(302),  # an alert about order 302, never added to the cost
    )
    cost = pipeline.compute_total_material_cost.fn(valid)
    assert by_key(cost, "total_material_cost") == {VALENCIA_B2B: Decimal("587.50"), MIAMI_B2B: Decimal("499.95")}


def test_total_material_cost_is_split_by_iso_week_monday_utc():
    valid = prepared(
        inbound_order_created(1, 1, 1000, timestamp="2026-12-06T23:59:59Z"),  # Sunday → week of Mon 2026-11-30
        inbound_order_created(2, 1, 2000, timestamp="2026-12-07T00:00:00Z"),  # Monday 00:00 UTC → new week
    )
    cost = pipeline.compute_total_material_cost.fn(valid)
    assert by_key(cost, "total_material_cost") == {
        ("valencia", "ventas-b2b", date(2026, 11, 30)): Decimal("10.00"),
        ("valencia", "ventas-b2b", date(2026, 12, 7)): Decimal("20.00")}


# ---------------------------------------------------------------- KPI: Kits entregados
def test_kits_delivered_count_counts_outbound_orders_not_units():
    """Kits entregados = number of outbound_order_created (orders), per office/programme/week."""
    valid = prepared(
        outbound_order_created(877, quantity=3),
        outbound_order_created(878, quantity=19),
        outbound_order_created(878, quantity=19),  # same order emitted twice (new eventId) → one fact
        outbound_order_created(879, quantity=1, programme_id="liderazgo-basico"),
        inbound_order_created(301, 40, 1250),      # not a delivery
    )
    kits = pipeline.compute_kits_delivered_count.fn(valid)
    assert by_key(kits, "kits_delivered_count") == {
        VALENCIA_B2B: 2, ("valencia", "liderazgo-basico", date(2026, 12, 7)): 1}


# ---------------------------------------------------------------- KPI: Frecuencia de escasez
def test_shortage_events_count_counts_threshold_crossings():
    valid = prepared(
        stock_threshold_triggered(877),
        stock_threshold_triggered(880),
        stock_threshold_triggered(890, office="miami"),
        outbound_order_created(877, 3),
    )
    shortages = pipeline.compute_shortage_events_count.fn(valid)
    assert by_key(shortages, "shortage_events_count") == {VALENCIA_B2B: 2, MIAMI_B2B: 1}


# ---------------------------------------------------------------- KPI: Frecuencia de variación de costo
def test_cost_variance_events_count_counts_variance_alerts():
    valid = prepared(kit_cost_variance_detected(302), kit_cost_variance_detected(303), inbound_order_created(302, 40, 1450))
    variances = pipeline.compute_cost_variance_events_count.fn(valid)
    assert by_key(variances, "cost_variance_events_count") == {VALENCIA_B2B: 2}


# ---------------------------------------------------------------- the four KPIs together
def test_assembled_row_has_the_four_kpis_and_never_mixes_currencies():
    valid = prepared(
        inbound_order_created(301, 40, 1250),
        outbound_order_created(877, 3),
        stock_threshold_triggered(877),
        inbound_order_created(501, 2, 5000, office="miami"),
    )
    rows = pipeline.assemble_weekly_office_program_rows.fn(
        valid, pipeline.compute_total_material_cost.fn(valid), pipeline.compute_kits_delivered_count.fn(valid),
        pipeline.compute_shortage_events_count.fn(valid), pipeline.compute_cost_variance_events_count.fn(valid))
    assert rows.to_dict(orient="records") == [
        {"office": "miami", "programme_id": "ventas-b2b", "week_start": date(2026, 12, 7),
         "total_material_cost": Decimal("100.00"), "kits_delivered_count": 0, "shortage_events_count": 0,
         "cost_variance_events_count": 0, "currency": "USD"},
        {"office": "valencia", "programme_id": "ventas-b2b", "week_start": date(2026, 12, 7),
         "total_material_cost": Decimal("500.00"), "kits_delivered_count": 1, "shortage_events_count": 1,
         "cost_variance_events_count": 0, "currency": "EUR"},
    ]


# ---------------------------------------------------------------- defensive behaviour
def test_prepare_rejects_malformed_events_instead_of_counting_them():
    """Null programme_id, a non-numeric or negative cost, a currency of the other office and a row whose
    tags are not an object: each is rejected with its reason, and none reaches any KPI."""
    good = inbound_order_created(301, 40, 1250)
    no_programme = inbound_order_created(302, 1, 100, programme_id=None)
    text_cost = inbound_order_created(303, 1, 100)
    text_cost["tags"]["total_cost_minor"] = "doce euros"
    negative_cost = inbound_order_created(304, 1, 100)
    negative_cost["tags"]["total_cost_minor"] = -500
    wrong_currency = outbound_order_created(877, 3)
    wrong_currency["tags"]["currency"] = "USD"
    broken = telemetry_row("outbound_order_created", {})
    broken["tags"] = None

    valid, stats = pipeline.prepare_weekly_source_events.fn(
        events(good, no_programme, text_cost, negative_cost, wrong_currency, broken), *WINDOW)

    assert stats.events_rejected == 5
    assert stats.rejection_reasons == {"missing_programme_id": 1, "invalid_total_cost": 2,
                                       "currency_office_mismatch": 1, "unknown_office": 1}
    assert by_key(pipeline.compute_total_material_cost.fn(valid), "total_material_cost") == {VALENCIA_B2B: Decimal("500.00")}
    assert pipeline.compute_kits_delivered_count.fn(valid).empty


def test_kpi_tasks_refuse_input_that_was_not_prepared():
    raw = events(inbound_order_created(301, 40, 1250))  # raw telemetry rows, not prepare_weekly_source_events output
    with pytest.raises(ValueError, match="prepare_source_events"):
        pipeline.compute_total_material_cost.fn(raw)
    with pytest.raises(TypeError, match="prepared events DataFrame"):
        pipeline.compute_kits_delivered_count.fn([{"event_type": "outbound_order_created"}])


def test_total_material_cost_refuses_a_bad_cost_that_skipped_validation():
    valid = prepared(inbound_order_created(301, 40, 1250))
    valid.loc[valid.index[0], "total_cost_minor"] = None  # a null where a cost is required
    with pytest.raises(ValueError, match="non-negative number"):
        pipeline.compute_total_material_cost.fn(valid)


def test_a_week_without_source_events_produces_no_rows():
    valid = prepared()
    for kpi_task in (pipeline.compute_total_material_cost, pipeline.compute_kits_delivered_count,
                     pipeline.compute_shortage_events_count, pipeline.compute_cost_variance_events_count):
        assert kpi_task.fn(valid).empty
