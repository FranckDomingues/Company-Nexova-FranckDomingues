"""TelemetryEvent: the standard envelope from docs/telemetry/telemetry-plan.md (section 5).

`properties` is validated per event_type against docs/telemetry/event-schemas.json in the storage phase;
the stub only checks the envelope.
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

EventType = Annotated[str, StringConstraints(pattern=r"^[a-z]+(_[a-z]+)+$", max_length=64)]
SchemaVersion = Annotated[str, StringConstraints(pattern=r"^\d+\.\d+\.\d+$")]
AppVersion = Annotated[str, StringConstraints(pattern=r"^[0-9A-Za-z._-]{1,40}$")]


class TelemetryEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eventId: UUID
    timestamp: AwareDatetime
    sessionId: UUID | None
    # Internal user id (TinyDB user_uuid) of the authenticated session; never e-mail or name.
    userId: UUID | None
    event_type: EventType
    schemaVersion: SchemaVersion
    requestId: UUID
    source: Literal["api", "backoffice_web", "job"]
    environment: Literal["production", "staging", "development", "test"]
    appVersion: AppVersion
    properties: dict[str, Any]


class TelemetryBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: Annotated[list[TelemetryEvent], Field(min_length=1, max_length=100)]


class TelemetryReceipt(BaseModel):
    received: int

