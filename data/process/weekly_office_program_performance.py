"""Pure Pandas transformation of the business performance pipeline (PIPELINE_DESIGN.md §6).

No I/O and no Prefect here: functions take DataFrames and return DataFrames, so they are testable without a
database and reusable by any flow. data/pipelines/pipeline.py wraps each one in a task of the
`transform_weekly_office_program_kpis` subflow (prepare_source_events + one function per KPI + assemble_weekly_rows).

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
    # A malformed row (tags null or not an object) becomes an event with no fields: validate() rejects it
    # (unknown_office) instead of the whole run failing on it.
    tags = pd.json_normalize([t if isinstance(t, dict) else {} for t in raw["tags"].tolist()])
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


REQUIRED_VALID_COLUMNS = ["office", "programme_id", "week_start", "event_type", "total_cost_minor"]


def _require(valid: pd.DataFrame, kpi: str) -> None:
    """Defensive check of the KPI functions' input: the prepared events (prepare_source_events)."""
    if not isinstance(valid, pd.DataFrame):
        raise TypeError(f"{kpi}: expected the prepared events DataFrame, got {type(valid).__name__}")
    missing = [c for c in REQUIRED_VALID_COLUMNS if c not in valid.columns]
    if missing:
        raise ValueError(f"{kpi}: prepared events lack columns {missing}; run prepare_source_events first")


def _count(valid: pd.DataFrame, event_type: str, column: str) -> pd.DataFrame:
    _require(valid, column)
    hits = valid.loc[valid["event_type"] == event_type]
    counted = hits.groupby(KEY).size().rename(column).reset_index() if len(hits) else pd.DataFrame(columns=[*KEY, column])
    return counted.astype({column: int})


def total_material_cost(valid: pd.DataFrame) -> pd.DataFrame:
    """KPI "Costo de material por oficina/programa" (BRIEFING §2, §4): Σ total_cost_minor / 100 of the week's
    inbound_order_created, per office × programme_id × week, in the office's own currency (never converted)."""
    _require(valid, "total_material_cost")
    inbound = valid.loc[valid["event_type"] == INBOUND]
    if inbound.empty:
        return pd.DataFrame(columns=[*KEY, "total_material_cost"])
    cost = pd.to_numeric(inbound["total_cost_minor"], errors="coerce")
    if cost.isna().any() or (cost < 0).any():
        raise ValueError("total_material_cost: total_cost_minor must be a non-negative number (validate() rejects it)")
    summed = inbound.assign(cost_minor=cost.astype("int64")).groupby(KEY, as_index=False)["cost_minor"].sum()
    # Minor units → amount with 2 decimals, exact (Decimal).
    summed["total_material_cost"] = [(Decimal(int(v)) / 100).quantize(Decimal("0.01")) for v in summed["cost_minor"]]
    return summed[[*KEY, "total_material_cost"]]


def kits_delivered_count(valid: pd.DataFrame) -> pd.DataFrame:
    """KPI "Kits entregados": number of outbound_order_created of the week."""
    return _count(valid, OUTBOUND, "kits_delivered_count")


def shortage_events_count(valid: pd.DataFrame) -> pd.DataFrame:
    """KPI "Frecuencia de escasez": number of stock_threshold_triggered of the week."""
    return _count(valid, SHORTAGE, "shortage_events_count")


def cost_variance_events_count(valid: pd.DataFrame) -> pd.DataFrame:
    """KPI "Frecuencia de variación de costo": number of kit_cost_variance_detected of the week."""
    return _count(valid, COST_VARIANCE, "cost_variance_events_count")


def assemble_weekly_rows(valid: pd.DataFrame, cost: pd.DataFrame, kits: pd.DataFrame, shortages: pd.DataFrame,
                         variances: pd.DataFrame) -> pd.DataFrame:
    """One row per office × programme_id × week that had any source event, with the four KPIs (0 when absent)
    and the office currency. EUR and USD stay in separate rows: never summed together (BRIEFING §7)."""
    _require(valid, "assemble_weekly_rows")
    if valid.empty:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)
    rows = valid[KEY].drop_duplicates()
    for part in (cost, kits, shortages, variances):
        rows = rows.merge(part, on=KEY, how="left")
    rows["total_material_cost"] = [v if isinstance(v, Decimal) else Decimal("0.00") for v in rows["total_material_cost"]]
    for column in ("kits_delivered_count", "shortage_events_count", "cost_variance_events_count"):
        rows[column] = rows[column].fillna(0).astype(int)
    rows["currency"] = rows["office"].map(OFFICE_CURRENCY)
    return rows[OUTPUT_COLUMNS].sort_values(KEY, kind="stable").reset_index(drop=True)


def aggregate(valid: pd.DataFrame) -> pd.DataFrame:
    """Steps 6–8 — the four KPIs of the prepared events, assembled into the destination rows."""
    if "week_start" not in valid.columns:
        valid = valid.assign(week_start=week_start(valid["timestamp"]) if len(valid) else [])
    return assemble_weekly_rows(valid, total_material_cost(valid), kits_delivered_count(valid),
                                shortage_events_count(valid), cost_variance_events_count(valid))


def prepare_source_events(raw: pd.DataFrame) -> tuple[pd.DataFrame, TransformStats]:
    """Steps 1–5 — flatten → keep the 4 source types → deduplicate → validate → ISO week. The prepared
    (valid) events are the input of every KPI function; the stats go to the run log."""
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
    valid = valid.assign(week_start=week_start(valid["timestamp"]) if len(valid) else pd.Series([], dtype="object"))
    orders = valid.loc[valid["event_type"].isin([INBOUND, OUTBOUND])]
    if not orders.empty:
        counted = (orders.assign(week=orders["week_start"].astype(str),
                                 kind=orders["event_type"].map({INBOUND: "inbound_events", OUTBOUND: "outbound_events"}))
                   .groupby(["office", "week", "kind"]).size())
        for (office, week, kind), n in counted.items():
            stats.valid_order_events.setdefault(office, {}).setdefault(week, {})[kind] = int(n)
    return valid, stats


def compute_weekly_kpis(raw: pd.DataFrame) -> tuple[pd.DataFrame, TransformStats]:
    """The whole §6 transformation: prepare_source_events → the four KPIs → assemble_weekly_rows."""
    valid, stats = prepare_source_events(raw)
    return aggregate(valid), stats
