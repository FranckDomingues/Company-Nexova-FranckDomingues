"""GET /telemetry/report — technical report served from services/telemetry/analysis.py, with a 60 s cache.

- Optional ISO 8601 `start_date` / `end_date` (UTC when no offset is given). Default: the last 7 days,
  `end_date = now` truncated to the minute (so repeated default requests within a minute share a cache key)
  and `start_date = end_date - 7 days`. The period is resolved ONCE here and passed to every metric.
- The pipeline does not run on every request: results are cached per (start_date, end_date) for 60 s in
  the process-wide TTLCache (app/cache.py).
- The analysis module (and Pandas) is loaded on the first report, not at API start-up, to keep the
  memory of the 256 MB production container low when nobody reads the report.
- Restricted to managers and admins: it is an engineering view of the whole system.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.auth import ManagerOrAdminUser
from app.cache import register
from app.sql_database import get_engine

router = APIRouter(prefix="/telemetry", tags=["Telemetry"])

REPORT_TTL_SECONDS = 60
DEFAULT_WINDOW = timedelta(days=7)
MAX_WINDOW = timedelta(days=366)
report_cache = register("telemetry_report", REPORT_TTL_SECONDS)

ANALYSIS_PATH = Path(__file__).resolve().parents[3] / "telemetry" / "analysis.py"
_analysis: ModuleType | None = None


def analysis_module() -> ModuleType:
    """services/telemetry/analysis.py, loaded once (same pattern as the incident analyzer)."""
    global _analysis
    if _analysis is None:
        spec = importlib.util.spec_from_file_location("nexova_telemetry_analysis", ANALYSIS_PATH)
        if spec is None or spec.loader is None:
            raise RuntimeError("Telemetry analysis module unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _analysis = module
    return _analysis


def report_engine() -> Engine:
    return get_engine()


class ReportPeriod(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: datetime = Field(alias="from")
    to: datetime


class TelemetryReport(BaseModel):
    period: ReportPeriod
    metrics: dict[str, list[dict[str, Any]]]


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def resolve_period(start_date: datetime | None, end_date: datetime | None, now: datetime | None = None) -> tuple[datetime, datetime]:
    """[start, end) in UTC. Missing end → now (to the minute); missing start → end − 7 days."""
    end = _utc(end_date) if end_date else (now or datetime.now(UTC)).replace(second=0, microsecond=0)
    start = _utc(start_date) if start_date else end - DEFAULT_WINDOW
    if start >= end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "start_date must be earlier than end_date")
    if end - start > MAX_WINDOW:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The report period cannot exceed 366 days")
    return start, end


def build_report(engine: Engine, start: datetime, end: datetime) -> dict[str, Any]:
    metrics = analysis_module().METRICS
    return {"period": {"from": start, "to": end},
            "metrics": {name: metric(engine, start, end) for name, metric in metrics.items()}}


@router.get("/report", response_model=TelemetryReport, response_model_by_alias=True)
def telemetry_report(
    _user: ManagerOrAdminUser,
    engine: Annotated[Engine, Depends(report_engine)],
    start_date: Annotated[datetime | None, Query(description="ISO 8601, inclusive. Default: end_date − 7 days.")] = None,
    end_date: Annotated[datetime | None, Query(description="ISO 8601, exclusive. Default: now (UTC).")] = None,
) -> dict[str, Any]:
    start, end = resolve_period(start_date, end_date)
    try:
        return report_cache.get_or_set((start.isoformat(), end.isoformat()), lambda: build_report(engine, start, end))
    except SQLAlchemyError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Telemetry storage unavailable") from None
