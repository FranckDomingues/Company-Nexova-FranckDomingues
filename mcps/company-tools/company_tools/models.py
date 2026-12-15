"""Tool contracts. Field names, ids and domain values are the ones of the Nexova API (services/api):
incidents → app/incidents/models.py, inventory → app/inventory_schemas.py. Only pydantic is imported so the API
test suite can load this module by path and check that both sides still agree (test_mcp_contract.py)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

# ----------------------------------------------------------------------------- incidents (Incident Manager)
IncidentCategory = Literal["technical_failure", "process_error", "client_complaint", "candidate_issue", "staff_issue",
                           "sla_breach", "data_quality", "other"]
IncidentStatus = Literal["open", "in_progress", "resolved", "discarded"]
IncidentOrigin = Literal["customer", "branch", "internal"]
Branch = Literal["central", "valencia_operations", "miami_office", "remote"]

# The lifecycle enforced by PATCH /api/incidents/{id}/status (app/incidents/router.py::_TRANSITIONS)
TRANSITIONS: dict[str, tuple[str, ...]] = {"open": ("in_progress", "discarded"), "in_progress": ("resolved", "discarded"),
                                           "resolved": (), "discarded": ()}


class Incident(BaseModel):
    """A ticket of the Incident Manager (GET /api/incidents/{id})."""
    id: int
    title: str
    description: str
    category: IncidentCategory
    status: IncidentStatus
    origin: IncidentOrigin
    branch: Branch
    created_at: datetime
    updated_at: datetime
    allowed_next_status: list[IncidentStatus] = Field(description="Statuses this ticket can move to next (lifecycle)")


class IncidentListItem(BaseModel):
    """A row of GET /api/incidents (no description)."""
    id: int
    title: str
    category: IncidentCategory
    status: IncidentStatus
    origin: IncidentOrigin
    branch: Branch
    created_at: datetime


class IncidentList(BaseModel):
    incidents: list[IncidentListItem]
    total_matches: int = Field(description="Matches before `limit` was applied")


# ----------------------------------------------------------------------------- inventory (read only)
InventoryCategory = Literal["training_kit", "certification", "onboarding_equipment"]
Office = Literal["Valencia", "Miami"]
Currency = Literal["EUR", "USD"]
InventoryAction = Literal["list", "get", "create", "update", "delete", "adjust_stock"]
READ_ACTIONS = ("list", "get")


class InventoryItem(BaseModel):
    """A product of GET /inventory/products (stock = inbound − outbound orders)."""
    id: int
    name: str
    sku: str
    category: InventoryCategory
    office: Office
    programme_id: str | None
    min_stock: int
    currency: Currency
    current_stock: int
    below_min_stock: bool


class InventoryResult(BaseModel):
    items: list[InventoryItem]
    total_matches: int
