"""HTTP endpoints of Nexova's centralized incident manager (/api/incidents).

Error contract of this router (unchanged from the incident-manager milestone): validation errors are
HTTP 400 with safe `field_errors`, missing IDs are 404 and unexpected failures are a generic 500.
It is scoped to these routes through `IncidentRoute`, so the rest of the API keeps FastAPI's 422.
"""
import logging
from collections import Counter
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import cache
from app.incidents.database import get_session
from app.incidents.models import (
    Branch,
    Incident,
    IncidentCategory,
    IncidentCreate,
    IncidentListItem,
    IncidentOrigin,
    IncidentStatus,
    IncidentStatusUpdate,
    IncidentSummary,
)
from app.incidents.orm import IncidentRecord, to_incident

logger = logging.getLogger("nexova.api")


class IncidentRoute(APIRoute):
    """Applies the incident-manager error contract to this router only."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original(request)
            except RequestValidationError as exc:
                fields = {str(error.get("loc", ["request"])[-1]): "This value is required or invalid." for error in exc.errors()}
                return JSONResponse(status_code=400, content={"message": "Please check the highlighted fields.", "field_errors": fields})
            except StarletteHTTPException:
                raise
            except Exception as exc:  # noqa: BLE001 - sanitized on purpose
                logger.error("Unhandled API error: %s", type(exc).__name__)
                return JSONResponse(status_code=500, content={"message": "An unexpected server error occurred. Please try again."})

        return handler


router = APIRouter(prefix="/api/incidents", tags=["Incident manager"], route_class=IncidentRoute)

# CACHING_REPORT.md: shared (non-personal) dashboard reads, 30 s TTL, cleared on every incident write.
# Values are the final JSON bytes, so a hit skips the query *and* the serialization of the whole list.
INCIDENT_LIST_CACHE = cache.register("incidents:list", ttl_seconds=30, max_entries=256)
INCIDENT_SUMMARY_CACHE = cache.register("incidents:summary", ttl_seconds=30, max_entries=1)
_LIST_JSON = TypeAdapter(list[IncidentListItem])
_SUMMARY_JSON = TypeAdapter(IncidentSummary)


def _invalidate_incident_reads() -> None:
    INCIDENT_LIST_CACHE.invalidate()
    INCIDENT_SUMMARY_CACHE.invalidate()


def _json(body: bytes) -> Response:
    return Response(content=body, media_type="application/json")


def _safe_db(action):
    try:
        return action()
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        logger.error("Database operation failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="Unable to complete the request. Please try again.") from None


@router.post("", response_model=Incident, status_code=201)
def create_incident(payload: IncidentCreate, session: Session = Depends(get_session)):
    def operation():
        now = datetime.now(timezone.utc)
        record = IncidentRecord(**payload.model_dump(mode="json"), created_at=now, updated_at=now)
        session.add(record)
        session.commit()
        _invalidate_incident_reads()
        session.refresh(record)
        return to_incident(record)
    return _safe_db(operation)


@router.get("", response_model=list[IncidentListItem])
def list_incidents(
    status: IncidentStatus | None = None, origin: IncidentOrigin | None = None,
    branch: Branch | None = None, category: IncidentCategory | None = None,
    session: Session = Depends(get_session),
):
    def operation():
        query = select(IncidentRecord).order_by(IncidentRecord.created_at.desc(), IncidentRecord.id.desc())
        for field, value in (("status", status), ("origin", origin), ("branch", branch), ("category", category)):
            if value is not None:
                query = query.where(getattr(IncidentRecord, field) == value.value)
        items = [IncidentListItem.model_validate(record, from_attributes=True) for record in session.scalars(query).all()]
        return _LIST_JSON.dump_json(items)
    # Key = the full filter combination; the response is the same for every caller (no auth, no user data).
    key = tuple(value.value if value is not None else None for value in (status, origin, branch, category))
    return _json(INCIDENT_LIST_CACHE.get_or_set(key, lambda: _safe_db(operation)))


@router.get("/summary", response_model=IncidentSummary)
def incident_summary(session: Session = Depends(get_session)):
    def operation():
        records = session.scalars(select(IncidentRecord)).all()
        def counts(field, enum_type):
            totals = Counter(getattr(record, field) for record in records)
            return {item.value: totals.get(item.value, 0) for item in enum_type}
        summary = {"total": len(records), "by_status": counts("status", IncidentStatus),
                   "by_category": counts("category", IncidentCategory), "by_origin": counts("origin", IncidentOrigin),
                   "by_branch": counts("branch", Branch)}
        return _SUMMARY_JSON.dump_json(IncidentSummary.model_validate(summary))
    return _json(INCIDENT_SUMMARY_CACHE.get_or_set("summary", lambda: _safe_db(operation)))


@router.get("/{incident_id}", response_model=Incident)
def get_incident(incident_id: int, session: Session = Depends(get_session)):
    def operation():
        record = session.get(IncidentRecord, incident_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Incident not found.")
        return to_incident(record)
    return _safe_db(operation)


_TRANSITIONS = {"open": {"in_progress", "discarded"}, "in_progress": {"resolved", "discarded"}, "resolved": set(), "discarded": set()}


@router.patch("/{incident_id}/status", response_model=Incident)
def update_status(incident_id: int, payload: IncidentStatusUpdate, session: Session = Depends(get_session)):
    def operation():
        record = session.get(IncidentRecord, incident_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Incident not found.")
        if payload.status.value not in _TRANSITIONS[record.status]:
            raise HTTPException(status_code=400, detail="This status change is not allowed. Choose a valid next step.")
        record.status = payload.status.value
        record.updated_at = datetime.now(timezone.utc)
        session.commit()
        _invalidate_incident_reads()
        session.refresh(record)
        return to_incident(record)
    return _safe_db(operation)
