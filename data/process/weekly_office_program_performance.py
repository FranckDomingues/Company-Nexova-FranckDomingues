"""Pure Pandas transformation of the business performance pipeline (PIPELINE_DESIGN.md §6).

No I/O and no Prefect here: functions take DataFrames and return DataFrames, so they are testable without a
database and reusable by any flow. data/pipelines/pipeline.py wraps them in the `transform_weekly_kpis` task.

Input: rows of public.telemetry_events with columns id, timestamp, event_type, tags (dict: properties + _envelope).
Output: one row per office × programme_id × ISO week (week_start = Monday, UTC) with the four BRIEFING KPIs:
  total_material_cost        ← Σ total_cost_minor / 100 of inbound_order_created   (Costo de material)
  kits_delivered_count       ← number of outbound_order_created                     (Kits entregados)
  shortage_events_count      ← number of stock_threshold_triggered                  (Frecuencia de escasez)
  cost_variance_events_count ← number of kit_cost_variance_detected                 (Frecuencia de variación de costo)
  currency                   ← EUR for valencia, USD for miami (never converted, never mixed)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

import pandas as pd

INBOUND = "inbound_order_created"
OUTBOUND = "outbound_order_created"
SHORTAGE = "stock_threshold_triggered"
COST_VARIANCE = "kit_cost_variance_detected"
SOURCE_EVENT_TYPES = (INBOUND, OUTBOUND, SHORTAGE, COST_VARIANCE)
OFFICE_CURRENCY = {"valencia": "EUR", "miami": "USD"}
KEY = ["office", "programme_id", "week_start"]
OUTPUT_COLUMNS = [*KEY, "total_material_cost", "kits_delivered_count", "shortage_events_count",
                  "cost_variance_events_count", "currency"]
MAX_ERROR_EVENT_IDS = 50
# Fields read from tags; anything else in tags is ignored (properties are allowlisted at capture).
TAG_FIELDS = ["office", "programme_id", "currency", "order_id", "trigger_order_id", "product_id", "total_cost_minor"]


@dataclass
class TransformStats:
    events_in: int = 0
    events_deduplicated: int = 0
    events_rejected: int = 0
    rejected_event_ids: list[str] = field(default_factory=list)
    rejection_reasons: dict[str, int] = field(default_factory=dict)
    source_max_timestamp: pd.Timestamp | None = None
    # valid (deduplicated) order events per office and week, compared with the domain tables in the run log
    valid_order_events: dict[str, dict[str, dict[str, int]]] = field(default_factory=dict)


def flatten(raw: pd.DataFrame) -> pd.DataFrame:
    """Step 1 — one column per used tag field plus event_id (from tags._envelope.eventId)."""
    columns = ["id", "timestamp", "event_type", "event_id", *TAG_FIELDS]
    if raw.empty:
        return pd.DataFrame(columns=columns)
    tags = pd.json_normalize(raw["tags"].tolist())
    flat = pd.DataFrame({
        "id": raw["id"].astype(str).to_numpy(),
        "timestamp": pd.to_datetime(raw["timestamp"], utc=True).to_numpy(),
        "event_type": raw["event_type"].to_numpy(),
        "event_id": tags.get("_envelope.eventId", pd.Series([None] * len(raw))).to_numpy(),
    })
    for name in TAG_FIELDS:
        flat[name] = tags[name].to_numpy() if name in tags else None
    flat["timestamp"] = pd.to_datetime(flat["timestamp"], utc=True)
    return flat[columns]


def business_key(flat: pd.DataFrame) -> pd.Series:
    """The business fact each event stands for: one order (or one threshold crossing per order and product)."""
    order = flat["order_id"].astype("Int64").astype(str)
    trigger = flat["trigger_order_id"].astype("Int64").astype(str)
    product = flat["product_id"].astype("Int64").astype(str)
    key = flat["event_type"] + ":" + order
    shortage = flat["event_type"] == SHORTAGE
    key = key.where(~shortage, SHORTAGE + ":" + trigger + ":" + product)
    # Without an order reference the fact cannot be identified: fall back to the event itself.
    missing = (shortage & flat["trigger_order_id"].isna()) | (~shortage & flat["order_id"].isna())
    return key.where(~missing, "event:" + flat["event_id"].astype(str))


def deduplicate(flat: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Steps 2–3 — first by eventId (client retries), then by business fact (same order emitted twice)."""
    ordered = flat.sort_values(["timestamp", "id"], kind="stable")
    by_event = ordered.drop_duplicates("event_id", keep="first")
    by_fact = by_event.loc[~business_key(by_event).duplicated(keep="first")]
    return by_fact, len(flat) - len(by_fact)


def validate(flat: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Step 4 — reject rows whose office, programme or currency would corrupt a KPI. Returns (valid, rejected)."""
    reason = pd.Series(pd.NA, index=flat.index, dtype="object")
    expected_currency = flat["office"].map(OFFICE_CURRENCY)
    reason = reason.mask(reason.isna() & expected_currency.isna(), "unknown_office")
    reason = reason.mask(reason.isna() & flat["programme_id"].isna(), "missing_programme_id")
    reason = reason.mask(reason.isna() & (flat["currency"] != expected_currency), "currency_office_mismatch")
    inbound_cost = pd.to_numeric(flat["total_cost_minor"], errors="coerce")
    reason = reason.mask(reason.isna() & (flat["event_type"] == INBOUND) & ~(inbound_cost >= 0), "invalid_total_cost")
    rejected = flat.loc[reason.notna()].assign(reason=reason[reason.notna()])
    return flat.loc[reason.isna()], rejected


def week_start(timestamps: pd.Series) -> pd.Series:
    """Step 5 — Monday 00:00 UTC of the ISO week, as a date."""
    utc = pd.to_datetime(timestamps, utc=True)
    return (utc.dt.normalize() - pd.to_timedelta(utc.dt.weekday, unit="D")).dt.date


def aggregate(valid: pd.DataFrame) -> pd.DataFrame:
    """Steps 6–8 — group by office × programme_id × week_start and compute the four KPIs."""
    if valid.empty:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)
    frame = valid.assign(
        week_start=week_start(valid["timestamp"]),
        cost_minor=pd.to_numeric(valid["total_cost_minor"], errors="coerce").where(valid["event_type"] == INBOUND, 0).fillna(0),
        is_outbound=(valid["event_type"] == OUTBOUND).astype(int),
        is_shortage=(valid["event_type"] == SHORTAGE).astype(int),
        is_variance=(valid["event_type"] == COST_VARIANCE).astype(int),
    )
    grouped = frame.groupby(KEY, as_index=False).agg(
        cost_minor=("cost_minor", "sum"),
        kits_delivered_count=("is_outbound", "sum"),
        shortage_events_count=("is_shortage", "sum"),
        cost_variance_events_count=("is_variance", "sum"),
    )
    # Minor units → amount with 2 decimals, exact (Decimal), in the office's own currency.
    grouped["total_material_cost"] = [(Decimal(int(v)) / 100).quantize(Decimal("0.01")) for v in grouped["cost_minor"]]
    grouped["currency"] = grouped["office"].map(OFFICE_CURRENCY)
    for column in ("kits_delivered_count", "shortage_events_count", "cost_variance_events_count"):
        grouped[column] = grouped[column].astype(int)
    return grouped[OUTPUT_COLUMNS].sort_values(KEY, kind="stable").reset_index(drop=True)


def compute_weekly_kpis(raw: pd.DataFrame) -> tuple[pd.DataFrame, TransformStats]:
    """The whole §6 transformation: flatten → deduplicate → validate → week → aggregate."""
    stats = TransformStats(events_in=len(raw))
    flat = flatten(raw)
    flat = flat.loc[flat["event_type"].isin(SOURCE_EVENT_TYPES)]
    if not flat.empty:
        stats.source_max_timestamp = flat["timestamp"].max()
    unique, stats.events_deduplicated = deduplicate(flat)
    valid, rejected = validate(unique)
    stats.events_rejected = len(rejected)
    stats.rejected_event_ids = rejected["event_id"].astype(str).head(MAX_ERROR_EVENT_IDS).tolist()
    stats.rejection_reasons = {str(k): int(v) for k, v in rejected["reason"].value_counts().items()} if len(rejected) else {}
    orders = valid.loc[valid["event_type"].isin([INBOUND, OUTBOUND])]
    if not orders.empty:
        counted = (orders.assign(week=week_start(orders["timestamp"]).astype(str),
                                 kind=orders["event_type"].map({INBOUND: "inbound_events", OUTBOUND: "outbound_events"}))
                   .groupby(["office", "week", "kind"]).size())
        for (office, week, kind), n in counted.items():
            stats.valid_order_events.setdefault(office, {}).setdefault(week, {})[kind] = int(n)
    return aggregate(valid), stats
