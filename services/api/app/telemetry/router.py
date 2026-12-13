"""POST /telemetry/events — temporary verification stub.

It accepts a batch, logs how many events arrived and their event_type, and answers {"received": N}.
No persistence yet: the storage phase replaces this body with full validation and Supabase writes.
It is unauthenticated on purpose: navigator.sendBeacon cannot send an Authorization header.
"""

import logging

from fastapi import APIRouter

from app.telemetry.config import telemetry_endpoint
from app.telemetry.models import TelemetryBatch, TelemetryReceipt

router = APIRouter(prefix="/telemetry", tags=["Telemetry"])
logger = logging.getLogger("api.telemetry")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


@router.post("/events", response_model=TelemetryReceipt)
def receive_events(batch: TelemetryBatch) -> TelemetryReceipt:
    types = [event.event_type for event in batch.events]
    logger.info("[telemetry] received %d events: %s (endpoint=%s)", len(types), ", ".join(types), telemetry_endpoint())
    return TelemetryReceipt(received=len(types))
