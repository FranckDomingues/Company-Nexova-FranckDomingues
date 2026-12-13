"""POST /telemetry/events — validates each event and stores the valid ones in telemetry_events.

Same URL and envelope as the verification stub, so the backoffice TelemetryService did not change.
- The body is parsed laxly: `{"events": [<raw dict>, ...]}`. It is NOT typed as list[TelemetryEvent],
  because one bad event would then turn the whole batch into a 422.
- Each raw event goes through `TelemetryEvent.model_validate` (the unchanged model of the capture phase) and
  then through its own schema in event-schemas.json (allowlist, types, office→currency…). Failures are
  counted in `rejected`; the loop continues.
- The valid events are written with one bulk INSERT (app.telemetry.storage.insert_events).
- Response: {"received": N, "stored": M, "rejected": R}, HTTP 200 while the envelope itself is parseable.
  A storage failure answers 503 so the TelemetryService retries the batch with backoff.
It stays unauthenticated on purpose: navigator.sendBeacon cannot send an Authorization header.
"""

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from app.sql_database import get_db
from app.telemetry.config import telemetry_endpoint
from app.telemetry.contract import contract_errors
from app.telemetry.models import TelemetryEvent
from app.telemetry.storage import insert_events, to_row

router = APIRouter(prefix="/telemetry", tags=["Telemetry"])
logger = logging.getLogger("api.telemetry")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

MAX_BATCH = 100


class RawTelemetryBatch(BaseModel):
    """Lax envelope: only the shape {"events": [...]} is checked here, never the events themselves."""

    model_config = ConfigDict(extra="forbid")

    events: Annotated[list[Any], Field(max_length=MAX_BATCH)]


class TelemetryStorageReceipt(BaseModel):
    received: int
    stored: int
    rejected: int


def validate_event(raw: Any) -> tuple[TelemetryEvent | None, list[str]]:
    """(event, []) when it complies with the contract, (None, reasons) otherwise. Reasons never hold values."""
    if not isinstance(raw, dict):
        return None, ["$: not an object"]
    try:
        event = TelemetryEvent.model_validate(raw)
    except ValidationError as error:
        return None, [f"$.{'.'.join(str(p) for p in e['loc'])}: {e['type']}" for e in error.errors()]
    reasons = contract_errors(raw)
    return (None, reasons) if reasons else (event, [])


@router.post("/events", response_model=TelemetryStorageReceipt)
def receive_events(batch: RawTelemetryBatch, db: Annotated[Session, Depends(get_db)]) -> TelemetryStorageReceipt:
    rows: list[dict[str, Any]] = []
    rejected: list[str] = []
    for index, raw in enumerate(batch.events):
        event, reasons = validate_event(raw)
        if event is None:
            event_type = raw.get("event_type") if isinstance(raw, dict) and isinstance(raw.get("event_type"), str) else "?"
            rejected.append(f"#{index} {event_type[:64]}: {'; '.join(reasons[:3])}")
            continue
        rows.append(to_row(event))
    try:
        stored = insert_events(db, rows)
    except SQLAlchemyError:
        db.rollback()
        logger.error("[telemetry] storage failed for a batch of %d valid events", len(rows))
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Telemetry storage unavailable") from None
    logger.info("[telemetry] received %d, stored %d, rejected %d: %s (endpoint=%s)", len(batch.events), stored,
                len(rejected), ", ".join(row["event_type"] for row in rows), telemetry_endpoint())
    for line in rejected:
        logger.info("[telemetry] rejected %s", line)
    return TelemetryStorageReceipt(received=len(batch.events), stored=stored, rejected=len(rejected))
