"""Task 23: the company-tools MCP server (mcps/company-tools/) describes the API with its own pydantic models, since it
is a separate project that only talks to the API over HTTP. These tests stop the two from drifting: same enum values,
same incident lifecycle, same inventory fields."""

from __future__ import annotations

import importlib.util
import typing
from pathlib import Path

from app.incidents import router as incidents_router_module
from app.incidents.models import Branch, Incident, IncidentCategory, IncidentOrigin, IncidentStatus
from app.inventory_schemas import AssetResponse, Category, Currency, Office

MODELS = Path(__file__).resolve().parents[3] / "mcps" / "company-tools" / "company_tools" / "models.py"


def _load_mcp_models():
    spec = importlib.util.spec_from_file_location("company_tools_models_contract", MODELS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mcp = _load_mcp_models()


def test_incident_enums_match_the_incident_manager():
    for literal, enum in ((mcp.IncidentStatus, IncidentStatus), (mcp.IncidentCategory, IncidentCategory),
                          (mcp.IncidentOrigin, IncidentOrigin), (mcp.Branch, Branch)):
        assert set(typing.get_args(literal)) == {member.value for member in enum}


def test_status_transitions_match_the_api():
    api = incidents_router_module._TRANSITIONS
    assert {status: set(nxt) for status, nxt in mcp.TRANSITIONS.items()} == {status: set(nxt) for status, nxt in api.items()}


def test_incident_fields_are_the_api_fields():
    assert set(mcp.Incident.model_fields) - {"allowed_next_status"} == set(Incident.model_fields)


def test_inventory_contract_matches_the_api():
    assert typing.get_args(mcp.InventoryCategory) == typing.get_args(Category)
    assert typing.get_args(mcp.Office) == typing.get_args(Office)
    assert typing.get_args(mcp.Currency) == typing.get_args(Currency)
    assert set(mcp.InventoryItem.model_fields) - {"below_min_stock"} == set(AssetResponse.model_fields)
