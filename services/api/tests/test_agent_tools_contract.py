"""Task 22: the incident tool's typed contract uses the same field names and values as the Incident Manager."""

from __future__ import annotations

import sys
import typing

from app.incidents.models import Branch, Incident, IncidentCategory, IncidentListItem, IncidentOrigin, IncidentStatus
from app.incidents.router import router as incidents_router
from app.main import app  # noqa: F401 - loads services/agent as nexova_agent

tools = sys.modules["nexova_agent.tools.incidents"]


def test_enum_values_match_the_incident_manager():
    for literal, enum in ((tools.IncidentStatus, IncidentStatus), (tools.IncidentCategory, IncidentCategory),
                          (tools.IncidentOrigin, IncidentOrigin), (tools.Branch, Branch)):
        assert set(typing.get_args(literal)) == {member.value for member in enum}


def test_record_fields_are_the_incident_manager_fields():
    assert set(tools.IncidentRecord.model_fields) == set(Incident.model_fields)
    assert set(IncidentListItem.model_fields) <= set(tools.IncidentRecord.model_fields)


def test_filters_are_the_list_endpoint_query_parameters():
    route = next(r for r in incidents_router.routes if r.path == "/api/incidents" and "GET" in r.methods)
    params = {p.name for p in route.dependant.query_params}
    assert params == set(tools.IncidentLookupInput.model_fields) - {"incident_id", "limit"}
