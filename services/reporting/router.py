"""services/reporting — business reporting endpoints of the weekly office × programme pipeline.

Separate from services/telemetry/ and GET /telemetry/report. No ETL here: every endpoint imports its
function from data/pipelines/ (queries.py, triggers.py), which read the reporting schema or start the flow.
Audience: Laura (CEO) and Elena (L&D) → manager or admin role, like the technical report.

  GET  /reporting/weekly-office-program-performance?week_start=YYYY-MM-DD   KPI rows (BRIEFING §6 contract)
  GET  /reporting/pipeline-runs/latest                                      status + metadata of the last run
  POST /reporting/pipeline-runs                                             manual run → 202 (409 if one is running)
"""

from __future__ import annotations

import importlib.util
from datetime import date, datetime
from pathlib import Path
from types import ModuleType
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.auth import ManagerOrAdminUser
from app.sql_database import get_engine

PIPELINES_DIR = Path(__file__).resolve().parents[2] / "data" / "pipelines"
_modules: dict[str, ModuleType] = {}


def pipelines_module(name: str) -> ModuleType:
    """data/pipelines/<name>.py, loaded once by file path (data/ is not an installed package)."""
    if name not in _modules:
        spec = importlib.util.spec_from_file_location(f"nexova_pipelines_{name}", PIPELINES_DIR / f"{name}.py")
        if spec is None or spec.loader is None:
            raise RuntimeError(f"data/pipelines/{name}.py unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _modules[name] = module
    return _modules[name]


def pipeline_function(module: str, name: str) -> Any:
    """A function of data/pipelines/<module>.py. The API image ships neither data/ nor Prefect (decision of
    task 12: the pipeline runs in its own environment, PIPELINE_PYTHON), so a missing file is a 503, not a 500."""
    try:
        return getattr(pipelines_module(module), name)
    except OSError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The reporting pipeline is not deployed here") from None


def reporting_engine() -> Engine:
    return get_engine()


router = APIRouter(prefix="/reporting", tags=["Reporting"])
EngineDep = Annotated[Engine, Depends(reporting_engine)]


class WeeklyPerformanceEntry(BaseModel):
    office: Literal["valencia", "miami"]
    programme_id: str
    total_material_cost: float
    kits_delivered_count: int
    shortage_events_count: int
    cost_variance_events_count: int
    currency: Literal["EUR", "USD"]


class WeeklyPerformance(BaseModel):
    week_start: date | None
    entries: list[WeeklyPerformanceEntry]


class PipelineRun(BaseModel):
    model_config = ConfigDict(extra="ignore")
    run_id: str
    pipeline_name: str
    status: Literal["running", "completed", "failed"]
    phase: str
    trigger: Literal["scheduled", "manual", "backfill"]
    started_at: datetime
    finished_at: datetime | None
    window_start: date | None
    window_end: date | None
    events_extracted: int
    events_deduplicated: int
    events_rejected: int
    rows_computed: int
    rows_upserted: int
    rows_removed: int
    source_max_timestamp: datetime | None
    reconciliation: dict[str, Any] | None
    optional_steps: dict[str, Any] | None
    error_message: str | None


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    week_start: date | None = Field(default=None, description="Last ISO week to recompute (a Monday). Default: current week.")
    lookback_weeks: int = Field(default=2, ge=1, le=104)


class RunAccepted(BaseModel):
    run_id: str
    status: Literal["running"]


def _monday(value: date | None) -> date | None:
    if value is not None and value.weekday() != 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "week_start must be a Monday (ISO week start)")
    return value


@router.get("/weekly-office-program-performance", response_model=WeeklyPerformance)
def weekly_office_program_performance(
    _user: ManagerOrAdminUser,
    engine: EngineDep,
    week_start: Annotated[date | None, Query(description="ISO week (Monday). Default: latest computed week.")] = None,
) -> dict[str, Any]:
    try:
        return pipeline_function("queries", "get_weekly_performance")(engine, _monday(week_start))
    except SQLAlchemyError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Reporting storage unavailable") from None


@router.get("/pipeline-runs/latest", response_model=PipelineRun)
def latest_pipeline_run(_user: ManagerOrAdminUser, engine: EngineDep) -> dict[str, Any]:
    try:
        run = pipeline_function("queries", "get_latest_run")(engine)
    except SQLAlchemyError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Reporting storage unavailable") from None
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The pipeline has not run yet")
    return run


@router.post("/pipeline-runs", response_model=RunAccepted, status_code=status.HTTP_202_ACCEPTED)
def trigger_pipeline_run(user: ManagerOrAdminUser, engine: EngineDep,
                         body: Annotated[RunRequest | None, Body()] = None) -> dict[str, str]:
    request = body or RunRequest()
    trigger_manual_run = pipeline_function("triggers", "trigger_manual_run")
    run_already_running = pipeline_function("triggers", "RunAlreadyRunning")
    try:
        run_id = trigger_manual_run(engine, requested_by=str(user.get("user_uuid") or ""),
                                             week_start=_monday(request.week_start),
                                             lookback_weeks=request.lookback_weeks)
    except run_already_running as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, {"message": "A pipeline run is already in progress",
                                                       "run_id": exc.run_id}) from None
    except SQLAlchemyError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Reporting storage unavailable") from None
    except OSError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The pipeline could not be started") from None
    return {"run_id": run_id, "status": "running"}
