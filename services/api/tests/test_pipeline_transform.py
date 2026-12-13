"""Business performance pipeline — pure transformation (data/process) and window rules (data/pipelines).

Pandas only: no database, no Prefect. These run in CI. The KPI definitions checked here are the four of
the data-pipelines BRIEFING §2/§4 (cost = Σ total_cost_minor of inbound_order_created; counts of
outbound_order_created, stock_threshold_triggered and kit_cost_variance_detected).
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

REPO = Path(__file__).resolve().parents[3]


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


kpis = load(REPO / "data/process/weekly_office_program_performance.py", "wopp_transform_under_test")
store = load(REPO / "data/pipelines/reporting_store.py", "reporting_store_under_test")


def row(event_type, ts="2026-12-09T10:00:00Z", office="valencia", programme="ventas-b2b", currency=None,
        order_id=1, event_id=None, **extra):
    tags = {"office": office, "programme_id": programme, "currency": currency or {"valencia": "EUR", "miami": "USD"}.get(office, "EUR"),
            "product_id": 7, "_envelope": {"eventId": event_id or str(uuid4())}}
    if event_type == "stock_threshold_triggered":
        tags["trigger_order_id"] = order_id
    else:
        tags["order_id"] = order_id
    tags.update(extra)
    return {"id": str(uuid4()), "timestamp": pd.Timestamp(ts), "event_type": event_type, "tags": tags}


def frame(*rows):
    return pd.DataFrame(list(rows), columns=["id", "timestamp", "event_type", "tags"])


def test_the_four_kpis_follow_the_briefing_definitions():
    rows, stats = kpis.compute_weekly_kpis(frame(
        row("inbound_order_created", order_id=1, total_cost_minor=25000),
        row("inbound_order_created", order_id=2, total_cost_minor=7250),
        row("outbound_order_created", order_id=1, quantity=8),
        row("outbound_order_created", order_id=2, quantity=19),
        row("stock_threshold_triggered", order_id=2),
        row("kit_cost_variance_detected", order_id=2, total_cost_minor=999_999),  # not a cost: never summed
    ))
    assert rows.to_dict(orient="records") == [{
        "office": "valencia", "programme_id": "ventas-b2b", "week_start": date(2026, 12, 7),
        "total_material_cost": Decimal("322.50"),  # (25000 + 7250) / 100, exact
        "kits_delivered_count": 2,                  # orders, not units (BRIEFING: count of outbound_order_created)
        "shortage_events_count": 1, "cost_variance_events_count": 1, "currency": "EUR"}]
    assert stats.events_deduplicated == 0 and stats.events_rejected == 0


def test_client_retry_with_the_same_event_id_is_counted_once():
    retry = str(uuid4())
    rows, stats = kpis.compute_weekly_kpis(frame(row("outbound_order_created", order_id=5, event_id=retry),
                                                 row("outbound_order_created", order_id=5, event_id=retry)))
    assert rows["kits_delivered_count"].tolist() == [1] and stats.events_deduplicated == 1


def test_same_order_emitted_twice_with_different_event_ids_is_one_fact():
    rows, stats = kpis.compute_weekly_kpis(frame(row("inbound_order_created", order_id=9, total_cost_minor=1000),
                                                 row("inbound_order_created", order_id=9, total_cost_minor=1000)))
    assert rows["total_material_cost"].tolist() == [Decimal("10.00")] and stats.events_deduplicated == 1


def test_entries_and_exits_with_the_same_numeric_id_are_different_facts():
    rows, _ = kpis.compute_weekly_kpis(frame(row("inbound_order_created", order_id=3, total_cost_minor=500),
                                             row("outbound_order_created", order_id=3)))
    assert rows[["total_material_cost", "kits_delivered_count"]].to_dict(orient="records") == [
        {"total_material_cost": Decimal("5.00"), "kits_delivered_count": 1}]


def test_currencies_are_never_mixed_and_offices_are_reported_side_by_side():
    rows, _ = kpis.compute_weekly_kpis(frame(row("inbound_order_created", order_id=1, total_cost_minor=1000),
                                             row("inbound_order_created", office="miami", order_id=2, total_cost_minor=3000)))
    assert rows[["office", "total_material_cost", "currency"]].to_dict(orient="records") == [
        {"office": "miami", "total_material_cost": Decimal("30.00"), "currency": "USD"},
        {"office": "valencia", "total_material_cost": Decimal("10.00"), "currency": "EUR"}]


@pytest.mark.parametrize("bad, reason", [
    ({"office": "madrid"}, "unknown_office"),
    ({"programme": None}, "missing_programme_id"),
    ({"currency": "USD"}, "currency_office_mismatch"),
    ({"total_cost_minor": None}, "invalid_total_cost"),
])
def test_inconsistent_events_are_rejected_and_reported(bad, reason):
    good = row("inbound_order_created", order_id=1, total_cost_minor=1000)
    params = {"order_id": 2, "total_cost_minor": 1000, **bad}
    broken = row("inbound_order_created", **params)
    rows, stats = kpis.compute_weekly_kpis(frame(good, broken))
    assert len(rows) == 1 and rows["total_material_cost"].tolist() == [Decimal("10.00")]
    assert stats.events_rejected == 1 and stats.rejection_reasons == {reason: 1}
    assert stats.rejected_event_ids == [broken["tags"]["_envelope"]["eventId"]]


def test_week_start_is_the_iso_monday_in_utc():
    rows, _ = kpis.compute_weekly_kpis(frame(
        row("outbound_order_created", ts="2026-12-13T23:59:59Z", order_id=1),   # Sunday → week of Dec 7
        row("outbound_order_created", ts="2026-12-14T00:00:00Z", order_id=2),   # Monday → week of Dec 14
        row("outbound_order_created", ts="2026-12-14T01:30:00+02:00", order_id=3),  # = Dec 13 23:30 UTC
    ))
    assert dict(zip(rows["week_start"], rows["kits_delivered_count"])) == {date(2026, 12, 7): 2, date(2026, 12, 14): 1}


def test_valid_order_events_per_office_and_week_feed_the_reconciliation():
    _, stats = kpis.compute_weekly_kpis(frame(row("inbound_order_created", order_id=1, total_cost_minor=1),
                                              row("outbound_order_created", order_id=1),
                                              row("outbound_order_created", office="miami", order_id=2)))
    assert stats.valid_order_events == {"valencia": {"2026-12-07": {"inbound_events": 1, "outbound_events": 1}},
                                        "miami": {"2026-12-07": {"outbound_events": 1}}}


def test_no_events_gives_no_rows():
    rows, stats = kpis.compute_weekly_kpis(frame())
    assert rows.empty and list(rows.columns) == kpis.OUTPUT_COLUMNS and stats.source_max_timestamp is None


def test_unrelated_event_types_are_ignored():
    rows, _ = kpis.compute_weekly_kpis(frame(row("page_viewed", order_id=1), row("outbound_order_created", order_id=1)))
    assert rows["kits_delivered_count"].tolist() == [1]


@pytest.mark.parametrize("week_start, lookback, trigger, expected", [
    (None, 2, "manual", (date(2026, 12, 7), date(2026, 12, 21))),      # current week (Dec 14) + previous
    (None, 2, "scheduled", (date(2026, 11, 30), date(2026, 12, 14))),  # closed week (Dec 7) + previous
    (date(2026, 11, 2), 1, "manual", (date(2026, 11, 2), date(2026, 11, 9))),
])
def test_window_resolution(week_start, lookback, trigger, expected):
    assert store.resolve_window(week_start, lookback, trigger, today=date(2026, 12, 16)) == expected


def test_window_rejects_a_week_start_that_is_not_a_monday():
    with pytest.raises(ValueError):
        store.resolve_window(date(2026, 12, 9), 1, "manual")


def test_errors_never_carry_the_database_url():
    message = store.sanitize_error("connection to postgresql+psycopg://user:secret@db.example:6543/postgres failed")
    assert "secret" not in message and "[database url redacted]" in message
