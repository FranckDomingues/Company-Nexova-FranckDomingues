"""Incident lookup tool (task 22): reads the Incident Manager of services/api (GET /api/incidents[/{id}]).

- Typed contract: IncidentLookupInput → IncidentLookupOutput; field names and enum values are those of
  services/api/app/incidents/models.py (services/api/tests/test_agent_tools_contract.py guards the drift).
- Read-only: the tool only issues GET requests (it has no code path for POST/PATCH/DELETE).
- Real data over HTTP (option a of the statement): INCIDENTS_API_URL, default http://127.0.0.1:8000 — the API that
  hosts the agent. The Incident Manager has no authentication today; if INCIDENTS_API_TOKEN is set it is sent as a
  bearer token (read from the environment, never hard-coded).
- Explicit numeric timeout: TIMEOUT_SECONDS = 4.0 for connect + read (INCIDENTS_TOOL_TIMEOUT_SECONDS overrides).
- Fallback: a timeout, a network error, a 5xx or an unexpected body → status "unavailable"; a 404 → "not_found".
  The agent then says it could not confirm the ticket; it never invents a status.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger("nexova.agent.tools.incidents")

TIMEOUT_SECONDS = 4.0
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
MAX_RESULTS = 20

# Same values as services/api/app/incidents/models.py (IncidentStatus, IncidentCategory, IncidentOrigin, Branch).
IncidentStatus = Literal["open", "in_progress", "resolved", "discarded"]
IncidentCategory = Literal["technical_failure", "process_error", "client_complaint", "candidate_issue", "staff_issue",
                           "sla_breach", "data_quality", "other"]
IncidentOrigin = Literal["customer", "branch", "internal"]
Branch = Literal["central", "valencia_operations", "miami_office", "remote"]


class IncidentLookupInput(BaseModel):
    """One ticket by id, or the tickets that match the filters (newest first). Filters are ignored with an id."""
    model_config = ConfigDict(extra="forbid")
    incident_id: int | None = Field(default=None, ge=1, description="Ticket id (GET /api/incidents/{id})")
    status: IncidentStatus | None = None
    category: IncidentCategory | None = None
    origin: IncidentOrigin | None = None
    branch: Branch | None = None
    limit: int = Field(default=5, ge=1, le=MAX_RESULTS, description="Max tickets returned for a filtered search")


class IncidentRecord(BaseModel):
    """A ticket as the Incident Manager returns it. description/updated_at only exist in the detail endpoint."""
    model_config = ConfigDict(extra="ignore")
    id: int
    title: str
    category: IncidentCategory
    status: IncidentStatus
    origin: IncidentOrigin
    branch: Branch
    created_at: datetime
    updated_at: datetime | None = None
    description: str | None = None


class IncidentLookupOutput(BaseModel):
    status: Literal["ok", "not_found", "unavailable"]
    incidents: list[IncidentRecord] = []
    total_matches: int = 0                     # filtered search: matches before `limit`
    error: str | None = None                   # why it is unavailable (trace/log only, never shown to the user)
    duration_ms: float = 0.0


class IncidentsTool:
    name = "incident_lookup"

    def __init__(self, base_url: str | None = None, timeout: float | None = None, token: str | None = None,
                 transport: httpx.BaseTransport | None = None):
        self.base_url = (base_url or os.environ.get("INCIDENTS_API_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = float(timeout if timeout is not None else os.environ.get("INCIDENTS_TOOL_TIMEOUT_SECONDS", TIMEOUT_SECONDS))
        token = token if token is not None else os.environ.get("INCIDENTS_API_TOKEN", "").strip()
        self._headers = {"Accept": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})}
        self._transport = transport

    def lookup(self, request: IncidentLookupInput) -> IncidentLookupOutput:
        started = datetime.now()
        try:
            output = self._lookup(request)
        except httpx.TimeoutException:
            output = IncidentLookupOutput(status="unavailable", error=f"timeout after {self.timeout:g} s")
        except httpx.HTTPError as exc:
            output = IncidentLookupOutput(status="unavailable", error=f"{type(exc).__name__}: {str(exc)[:200]}")
        except (ValidationError, ValueError) as exc:
            output = IncidentLookupOutput(status="unavailable", error=f"unexpected response: {str(exc)[:200]}")
        output.duration_ms = round((datetime.now() - started).total_seconds() * 1000, 1)
        if output.status == "unavailable":
            logger.warning("incident_lookup unavailable: %s", output.error)
        return output

    def _lookup(self, request: IncidentLookupInput) -> IncidentLookupOutput:
        with httpx.Client(base_url=self.base_url, timeout=httpx.Timeout(self.timeout), headers=self._headers,
                          transport=self._transport) as client:
            if request.incident_id is not None:
                response = client.get(f"/api/incidents/{request.incident_id}")
                if response.status_code == 404:
                    return IncidentLookupOutput(status="not_found")
                response.raise_for_status()
                return IncidentLookupOutput(status="ok", incidents=[IncidentRecord.model_validate(response.json())], total_matches=1)
            params = {key: value for key, value in request.model_dump(include={"status", "category", "origin", "branch"}).items() if value}
            response = client.get("/api/incidents", params=params)
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, list):
                raise ValueError("list expected")
            matches = [IncidentRecord.model_validate(item) for item in body]
            return IncidentLookupOutput(status="ok", incidents=matches[:request.limit], total_matches=len(matches))
