"""MCP server over real HTTP: discovery, OAuth (MCP Auth), least privilege, every tool flow, error codes, logs."""

from __future__ import annotations

import json
import logging

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

pytestmark = pytest.mark.anyio

INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "raw", "version": "0"}}}
LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
CALL = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_incident", "arguments": {"incident_id": 1}}}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


def client(server, token):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return Client(StreamableHttpTransport(server["url"], headers=headers))


async def call(server, tool, args, token=None):
    async with client(server, token or server["token"]()) as c:
        return await c.call_tool(tool, args, raise_on_error=False)


def error_of(result) -> dict:
    assert result.is_error, result
    return json.loads(result.content[0].text)


# ------------------------------------------------------------------ discovery
async def test_discovery_lists_every_tool_with_description_and_schemas(server):
    async with client(server, server["token"]()) as c:
        tools = {t.name: t for t in await c.list_tools()}
    assert set(tools) == {"get_incident", "list_incidents", "create_incident", "update_incident_status", "query_inventory"}
    for tool in tools.values():
        assert len(tool.description) > 80 and "Scope:" in tool.description and "Errors:" in tool.description
        assert tool.input_schema["type"] == "object" and tool.output_schema and tool.annotations.title
    status = tools["update_incident_status"].input_schema["properties"]["status"]
    assert set(status["enum"]) == {"open", "in_progress", "resolved", "discarded"}
    assert "PATCH /api/incidents/{id}/status" in tools["update_incident_status"].description
    assert tools["query_inventory"].annotations.read_only_hint is True
    assert "INVENTORY_WRITE_FORBIDDEN" in tools["query_inventory"].description
    assert tools["create_incident"].input_schema["required"] == ["title", "description", "category", "origin", "branch"]


async def test_protected_resource_metadata_is_public_and_names_the_authorization_server(server):
    response = httpx.get(server["base"] + "/.well-known/oauth-protected-resource/mcp")
    assert response.status_code == 200
    body = response.json()
    assert body["resource"] == server["url"] and body["authorization_servers"] == ["http://issuer.test/realms/nexova"]
    assert set(body["scopes_supported"]) == {"incidents:read", "incidents:write", "inventory:read"}


# ------------------------------------------------------------------ authentication (transport, before MCP)
@pytest.mark.parametrize("payload", [INIT, LIST, CALL])
def test_without_a_token_nothing_is_reachable(server, payload):
    response = httpx.post(server["url"], json=payload, headers=HEADERS)
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert 'error="missing_auth_header"' in challenge
    assert f'resource_metadata="{server["base"]}/.well-known/oauth-protected-resource/mcp"' in challenge
    assert server["api"].requests == []


@pytest.mark.parametrize("make, expected", [
    (lambda s, k: s["token"](key=k["other"]), "invalid_token"),                   # signed with a key not in the JWKS
    (lambda s, k: s["token"](exp_in=-3600), "invalid_token"),                     # expired (beyond the 60 s leeway)
    (lambda s, k: "not-a-jwt", "invalid_token"),                                  # malformed
    (lambda s, k: s["token"](iss="http://evil.test/realms/x"), "invalid_issuer"), # another authorization server
    (lambda s, k: s["token"](aud="http://other-resource.test/mcp"), "invalid_audience"),  # issued for another resource
])
def test_invalid_tokens_get_distinct_401_errors(server, keys, make, expected):
    response = httpx.post(server["url"], json=LIST, headers={**HEADERS, "Authorization": f"Bearer {make(server, keys)}"})
    assert response.status_code == 401
    assert f'error="{expected}"' in response.headers["www-authenticate"]


def test_malformed_authorization_header(server):
    response = httpx.post(server["url"], json=LIST, headers={**HEADERS, "Authorization": "Basic abc"})
    assert response.status_code == 401 and 'error="invalid_auth_header_format"' in response.headers["www-authenticate"]


# ------------------------------------------------------------------ least privilege (tool level)
@pytest.mark.parametrize("tool, args, granted", [
    ("create_incident", {"title": "t", "description": "d", "category": "other", "origin": "internal", "branch": "central"},
     ("incidents:read",)),
    ("update_incident_status", {"incident_id": 1, "status": "in_progress"}, ("incidents:read", "inventory:read")),
    ("get_incident", {"incident_id": 1}, ("inventory:read",)),
    ("query_inventory", {}, ("incidents:read", "incidents:write")),
])
async def test_each_tool_requires_its_own_scope(server, tool, args, granted):
    result = await call(server, tool, args, token=server["token"](granted))
    body = error_of(result)
    assert body["error_code"] == "AUTHZ_INSUFFICIENT_SCOPE" and body["tool"] == tool
    assert body["required_scope"] not in body["granted_scopes"]
    assert [r for r in server["api"].requests if r[0] != "GET" or tool in ("get_incident", "query_inventory")] == []


# ------------------------------------------------------------------ ticket flows
async def test_ticket_full_flow_create_then_lifecycle_then_status(server):
    created = await call(server, "create_incident", {
        "title": "Candidato no se presentó", "description": "No acudió a la entrevista final con el cliente.",
        "category": "candidate_issue", "origin": "customer", "branch": "valencia_operations"})
    assert not created.is_error
    ticket = created.structured_content
    assert ticket["status"] == "open" and ticket["allowed_next_status"] == ["in_progress", "discarded"]

    moved = await call(server, "update_incident_status", {"incident_id": ticket["id"], "status": "in_progress"})
    assert moved.structured_content["status"] == "in_progress"
    resolved = await call(server, "update_incident_status", {"incident_id": ticket["id"], "status": "resolved"})
    assert resolved.structured_content["allowed_next_status"] == []

    status = await call(server, "get_incident", {"incident_id": ticket["id"]})
    assert status.structured_content["status"] == "resolved"
    assert ("PATCH", f"/api/incidents/{ticket['id']}/status") in server["api"].requests
    assert not any(m == "PATCH" and p == f"/api/incidents/{ticket['id']}" for m, p in server["api"].requests)


async def test_forbidden_transition_explains_the_allowed_next_steps(server):
    body = error_of(await call(server, "update_incident_status", {"incident_id": 1, "status": "resolved"}))
    assert body["error_code"] == "INVALID_STATUS_TRANSITION"
    assert body["current_status"] == "open" and body["allowed_next_status"] == ["in_progress", "discarded"]


async def test_unknown_ticket(server):
    assert error_of(await call(server, "get_incident", {"incident_id": 999}))["error_code"] == "INCIDENT_NOT_FOUND"
    body = error_of(await call(server, "update_incident_status", {"incident_id": 999, "status": "in_progress"}))
    assert body["error_code"] == "INCIDENT_NOT_FOUND"


async def test_list_filters_with_the_api_values(server):
    result = await call(server, "list_incidents", {"status": "in_progress", "branch": "valencia_operations"})
    assert [r["id"] for r in result.structured_content["incidents"]] == [2]
    assert ("GET", "/api/incidents") in server["api"].requests


@pytest.mark.parametrize("tool, args", [
    ("update_incident_status", {"incident_id": 1, "status": "closed"}),          # not a lifecycle status
    ("get_incident", {"incident_id": 0}),
    ("create_incident", {"title": "x", "description": "y", "category": "billing", "origin": "customer", "branch": "central"}),
    ("list_incidents", {"limit": 500}),
])
async def test_invalid_arguments_are_a_validation_error(server, tool, args):
    body = error_of(await call(server, tool, args))
    assert body["error_code"] == "VALIDATION_ERROR" and body["fields"]


async def test_api_down_is_reported_as_upstream_unavailable(server):
    server["api"].down = True
    assert error_of(await call(server, "get_incident", {"incident_id": 1}))["error_code"] == "UPSTREAM_UNAVAILABLE"


# ------------------------------------------------------------------ inventory (read only)
async def test_inventory_queries(server):
    listed = await call(server, "query_inventory", {"office": "Miami"})
    assert [i["sku"] for i in listed.structured_content["items"]] == ["ONB-LAP-02"]
    playground = await call(server, "query_inventory", {"action": "list", "office": "Miami", "changes": {}})
    assert playground.structured_content == listed.structured_content
    low = await call(server, "query_inventory", {"below_min_stock": True})
    assert [i["id"] for i in low.structured_content["items"]] == [2]
    one = await call(server, "query_inventory", {"action": "get", "sku": "KIT-XL-01"})
    assert one.structured_content["items"][0]["current_stock"] == 12
    missing = error_of(await call(server, "query_inventory", {"action": "get", "asset_id": 99}))
    assert missing["error_code"] == "INVENTORY_ITEM_NOT_FOUND"


@pytest.mark.parametrize("args", [
    {"action": "update", "asset_id": 1, "changes": {"current_stock": 999}},
    {"action": "adjust_stock", "asset_id": 2},
    {"action": "update", "changes": {}},
    {"action": "create", "changes": {"name": "Nuevo kit", "sku": "KIT-NEW"}},
    {"action": "delete", "asset_id": 1},
    {"action": "get", "asset_id": 1, "changes": {"min_stock": 0}},              # a read action carrying a write payload
])
async def test_any_inventory_write_is_rejected_explicitly(server, args):
    body = error_of(await call(server, "query_inventory", args))
    assert body["error_code"] == "INVENTORY_WRITE_FORBIDDEN" and "read-only" in body["message"]
    assert all(method == "GET" for method, _ in server["api"].requests)        # nothing but reads ever reached the API


async def test_a_write_tool_for_inventory_does_not_exist(server):
    result = await call(server, "update_inventory", {"asset_id": 1})
    assert result.is_error


# ------------------------------------------------------------------ invocation log
async def test_every_tool_call_is_logged_with_client_tool_and_result(server, caplog):
    caplog.set_level(logging.INFO, logger="nexova.mcp.invocations")
    await call(server, "get_incident", {"incident_id": 1})
    await call(server, "query_inventory", {"action": "update", "asset_id": 1})
    await call(server, "get_incident", {"incident_id": 1}, token=server["token"](("inventory:read",), client_id="reader"))
    lines = [json.loads(r.message) for r in caplog.records if r.name == "nexova.mcp.invocations"]
    assert [(l["tool"], l["client_id"], l["result"]) for l in lines] == [
        ("get_incident", "nexova-agent", "ok"),
        ("query_inventory", "nexova-agent", "INVENTORY_WRITE_FORBIDDEN"),
        ("get_incident", "reader", "AUTHZ_INSUFFICIENT_SCOPE")]
    assert all("duration_ms" in l and l["subject"] for l in lines)


def test_rejected_requests_are_logged(server, caplog):
    caplog.set_level(logging.INFO, logger="nexova.mcp.access")
    httpx.post(server["url"], json=LIST, headers=HEADERS)
    [line] = [json.loads(r.message) for r in caplog.records if r.name == "nexova.mcp.access"]
    assert line["status"] == 401 and "missing_auth_header" in line["www_authenticate"]
