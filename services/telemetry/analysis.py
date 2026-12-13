"""Technical telemetry report: operational metrics computed from telemetry_events with Pandas.

Every metric answers an engineering question about how the system behaves (volume, errors, failing API
routes, page load time); none answers a business question. Each function:

  1. loads   — SQL: only the event types it needs (`event_type IN (...)`) and the period
               (`timestamp >= start_date AND timestamp < end_date`, start inclusive, end exclusive, UTC);
  2. refines — Pandas: extracts its dimensions from `tags` and drops rows where they are missing;
  3. converts— `pd.to_datetime(..., utc=True)` before any time grouping;
  4. groups  — `groupby()` by a temporal and/or operational dimension;
  5. aggregates — `.count()`, `.sum()`, `.mean()`, `.max()` (no Python loops);
  6. serves  — `.reset_index().to_dict(orient="records")`, a JSON-serialisable list of dicts.

Functions are pure with respect to their arguments: they only read, never write or cache. The caller
(GET /telemetry/report) resolves the period once and passes the same start_date/end_date to every metric.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import JSON, DateTime, Numeric, Text, column, select, table
from sqlalchemy.engine import Engine

TELEMETRY_EVENTS = table(
    "telemetry_events",
    column("timestamp", DateTime(timezone=True)),
    column("service", Text),
    column("event_type", Text),
    column("level", Text),
    column("value", Numeric),
    column("tags", JSON),
)

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "api" / "app" / "telemetry" / "event-schemas.json"


def catalogued_event_types() -> tuple[str, ...]:
    """Every event_type of the approved plan (docs/telemetry/event-schemas.json, copy shipped with the API)."""
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return tuple(sorted(schema["definitions"]["events"]))


def _load(engine: Engine, start_date: datetime, end_date: datetime, event_types: tuple[str, ...],
          columns: tuple[str, ...]) -> pd.DataFrame:
    """Step 1 (SQL): rows of the given event types inside [start_date, end_date). Never the whole table."""
    query = (select(*(TELEMETRY_EVENTS.c[name] for name in columns))
             .where(TELEMETRY_EVENTS.c.timestamp >= start_date)
             .where(TELEMETRY_EVENTS.c.timestamp < end_date)
             .where(TELEMETRY_EVENTS.c.event_type.in_(event_types)))
    with engine.connect() as conn:
        rows = conn.execute(query).mappings().all()
    return pd.DataFrame(rows, columns=list(columns))


def _tag_columns(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Step 2 (Pandas): one column per tags key (missing keys become NaN)."""
    tags = pd.json_normalize(df["tags"].tolist()) if len(df) else pd.DataFrame()
    return df.drop(columns=["tags"]).join(tags.reindex(columns=keys).set_axis(df.index))


def _day(df: pd.DataFrame) -> pd.DataFrame:
    """Step 3: real datetimes in UTC, then the calendar day used for grouping."""
    df = df.assign(timestamp=pd.to_datetime(df["timestamp"], utc=True))
    return df.assign(date=df["timestamp"].dt.strftime("%Y-%m-%d"))


def events_per_day(engine: Engine, start_date: datetime, end_date: datetime) -> list[dict]:
    """How many events of each type does the system record per day? (volume and what dominates it)"""
    df = _load(engine, start_date, end_date, catalogued_event_types(), ("timestamp", "event_type"))
    df = df.dropna(subset=["event_type"])
    df = _day(df)
    grouped = df.groupby(["date", "event_type"])["event_type"].count().rename("events")
    return grouped.reset_index().to_dict(orient="records")


def error_rate_by_day(engine: Engine, start_date: datetime, end_date: datetime) -> list[dict]:
    """Which share of each service's events per day are errors or warnings? (system health trend)"""
    df = _load(engine, start_date, end_date, catalogued_event_types(), ("timestamp", "service", "level"))
    df = df.dropna(subset=["service", "level"])
    df = _day(df).assign(is_error=lambda d: d["level"].eq("error").astype(int),
                         is_warning=lambda d: d["level"].eq("warn").astype(int))
    grouped = df.groupby(["date", "service"]).agg(
        events=("level", "count"), errors=("is_error", "sum"), warnings=("is_warning", "sum"))
    grouped = grouped.assign(error_rate=(grouped["errors"] / grouped["events"]).round(4),
                             warning_rate=(grouped["warnings"] / grouped["events"]).round(4))
    return grouped.reset_index().to_dict(orient="records")


def api_failures_by_route(engine: Engine, start_date: datetime, end_date: datetime) -> list[dict]:
    """Which API routes fail for the operator, how (network vs. 5xx) and how long they took to fail?"""
    df = _load(engine, start_date, end_date, ("api_request_failed",), ("timestamp", "tags"))
    df = _tag_columns(df, ["route_template", "http_method", "failure_kind", "duration_ms"])
    df = df.dropna(subset=["route_template", "http_method", "failure_kind", "duration_ms"])
    df = _day(df).assign(duration_ms=lambda d: pd.to_numeric(d["duration_ms"], errors="coerce"))
    grouped = df.groupby(["date", "http_method", "route_template", "failure_kind"]).agg(
        failures=("failure_kind", "count"), avg_duration_ms=("duration_ms", "mean"), max_duration_ms=("duration_ms", "max"))
    grouped = grouped.assign(avg_duration_ms=grouped["avg_duration_ms"].round(1))
    return grouped.reset_index().to_dict(orient="records")


def page_load_by_section(engine: Engine, start_date: datetime, end_date: datetime) -> list[dict]:
    """How long do backoffice pages take to load per section and day? (front-end latency)"""
    df = _load(engine, start_date, end_date, ("page_load_measured",), ("timestamp", "tags"))
    df = _tag_columns(df, ["route_section", "load_ms", "ttfb_ms"])
    df = df.dropna(subset=["route_section", "load_ms", "ttfb_ms"])
    df = _day(df).assign(load_ms=lambda d: pd.to_numeric(d["load_ms"], errors="coerce"),
                         ttfb_ms=lambda d: pd.to_numeric(d["ttfb_ms"], errors="coerce"))
    grouped = df.groupby(["date", "route_section"]).agg(
        page_loads=("load_ms", "count"), avg_load_ms=("load_ms", "mean"), max_load_ms=("load_ms", "max"),
        avg_ttfb_ms=("ttfb_ms", "mean"))
    grouped = grouped.assign(avg_load_ms=grouped["avg_load_ms"].round(1), avg_ttfb_ms=grouped["avg_ttfb_ms"].round(1))
    return grouped.reset_index().to_dict(orient="records")


METRICS = {
    "events_per_day": events_per_day,
    "error_rate_by_day": error_rate_by_day,
    "api_failures_by_route": api_failures_by_route,
    "page_load_by_section": page_load_by_section,
}
