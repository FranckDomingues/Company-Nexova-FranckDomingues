"""Live check of a running company-tools MCP server (task 23): real Keycloak tokens, real Nexova API behind it.

Gets client-credentials tokens for the three demo clients and exercises every tool, the inventory write rejection
and the 401/403 cases, printing one line per check (tokens and secrets are never printed). Exit code 1 if any check
fails. It creates (and moves through its lifecycle) one demo ticket in the Incident Manager it points at: run it
only against a local/demo stack.

    set -a; . ./.env; set +a      # KC_TESTER_CLIENT_SECRET, KC_READER_CLIENT_SECRET, KC_AGENT_CLIENT_SECRET
    uv run python scripts/live_check.py --mcp http://localhost:8765/mcp --issuer http://localhost:8080/realms/nexova
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

import httpx
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

RESULTS: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    RESULTS.append((ok, name, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{'  — ' + detail if detail else ''}")


def token(issuer: str, client_id: str, secret_var: str) -> str:
    response = httpx.post(f"{issuer}/protocol/openid-connect/token", timeout=10, data={
        "grant_type": "client_credentials", "client_id": client_id, "client_secret": os.environ[secret_var]})
    response.raise_for_status()
    return response.json()["access_token"]


def error_of(result) -> dict:
    text = result.content[0].text if result.content else "{}"
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw": text}


async def call(url: str, bearer: str, tool: str, args: dict):
    async with Client(StreamableHttpTransport(url, headers={"Authorization": f"Bearer {bearer}"})) as client:
        return await client.call_tool(tool, args, raise_on_error=False)


async def main(url: str, issuer: str) -> int:
    base = url.rsplit("/mcp", 1)[0]
    # ---- discovery and transport-level auth
    prm = httpx.get(f"{base}/.well-known/oauth-protected-resource/mcp", timeout=10).json()
    check(prm.get("authorization_servers") == [issuer], "protected resource metadata names the issuer",
          f"resource={prm.get('resource')} scopes={prm.get('scopes_supported')}")
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                                          "clientInfo": {"name": "live-check", "version": "1"}}}
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    r = httpx.post(url, json=init, headers=headers, timeout=10)
    check(r.status_code == 401 and "resource_metadata" in r.headers.get("www-authenticate", ""),
          "no token → 401 with WWW-Authenticate resource_metadata", r.headers.get("www-authenticate", "")[:120])
    r = httpx.post(url, json=init, headers={**headers, "Authorization": "Bearer not-a-jwt"}, timeout=10)
    check(r.status_code == 401 and "invalid_token" in r.headers.get("www-authenticate", ""), "garbage token → 401 invalid_token")

    tester = token(issuer, "nexova-mcp-tester", "KC_TESTER_CLIENT_SECRET")
    reader = token(issuer, "nexova-inventory-reader", "KC_READER_CLIENT_SECRET")
    agent = token(issuer, "nexova-agent", "KC_AGENT_CLIENT_SECRET")

    async with Client(StreamableHttpTransport(url, headers={"Authorization": f"Bearer {tester}"})) as client:
        tools = {t.name: t for t in await client.list_tools()}
    check(set(tools) == {"create_incident", "get_incident", "list_incidents", "update_incident_status", "query_inventory"},
          "tools/list exposes the five tools", ", ".join(sorted(tools)))
    check(tools["query_inventory"].annotations.read_only_hint is True, "query_inventory is annotated read-only")

    # ---- incident lifecycle with the tester (all scopes)
    created = await call(url, tester, "create_incident", {
        "title": "Live check MCP: candidato sin confirmar entrevista", "description": "Ticket de demostración (tarea 23).",
        "category": "candidate_issue", "origin": "internal", "branch": "valencia_operations"})
    incident = created.structured_content or {}
    check(not created.is_error and incident.get("status") == "open", "create_incident → open", f"id={incident.get('id')}")
    iid = incident.get("id")
    moved = await call(url, tester, "update_incident_status", {"incident_id": iid, "status": "in_progress"})
    check(not moved.is_error and moved.structured_content["status"] == "in_progress", "update_incident_status open → in_progress")
    bad = await call(url, tester, "update_incident_status", {"incident_id": iid, "status": "open"})
    check(bad.is_error and error_of(bad).get("error_code") == "INVALID_STATUS_TRANSITION", "in_progress → open rejected",
          error_of(bad).get("error_code", ""))
    done = await call(url, tester, "update_incident_status", {"incident_id": iid, "status": "resolved"})
    check(not done.is_error and done.structured_content["status"] == "resolved", "update_incident_status in_progress → resolved")
    got = await call(url, tester, "get_incident", {"incident_id": iid})
    check(not got.is_error and got.structured_content["allowed_next_status"] == [], "get_incident: resolved is final")
    listed = await call(url, tester, "list_incidents", {"status": "resolved", "branch": "valencia_operations"})
    check(not listed.is_error and any(i["id"] == iid for i in listed.structured_content["incidents"]),
          "list_incidents filters by status + branch", f"total_matches={listed.structured_content['total_matches']}")
    missing = await call(url, tester, "get_incident", {"incident_id": 999999})
    check(missing.is_error and error_of(missing).get("error_code") == "INCIDENT_NOT_FOUND", "unknown ticket → INCIDENT_NOT_FOUND")
    invalid = await call(url, tester, "create_incident", {"title": "x", "description": "y", "category": "nope",
                                                          "origin": "internal", "branch": "valencia_operations"})
    check(invalid.is_error and error_of(invalid).get("error_code") == "VALIDATION_ERROR", "bad category → VALIDATION_ERROR")

    # ---- inventory: read allowed, writes refused
    inv = await call(url, reader, "query_inventory", {"action": "list", "office": "Miami"})
    items = (inv.structured_content or {}).get("items", [])
    check(not inv.is_error and items and all(i["office"] == "Miami" for i in items), "query_inventory list (reader token)",
          f"{len(items)} Miami items, below_min={[i['sku'] for i in items if i['below_min_stock']]}")
    one = await call(url, reader, "query_inventory", {"action": "get", "asset_id": items[0]["id"] if items else 1})
    check(not one.is_error and len(one.structured_content["items"]) == 1, "query_inventory get")
    for action in ("create", "update", "delete", "adjust_stock"):
        w = await call(url, tester, "query_inventory", {"action": action, "asset_id": 1, "changes": {"current_stock": 999}})
        check(w.is_error and error_of(w).get("error_code") == "INVENTORY_WRITE_FORBIDDEN", f"inventory {action} → INVENTORY_WRITE_FORBIDDEN")

    # ---- scopes (403-equivalent: the token is valid, the scope is not)
    denied = await call(url, reader, "create_incident", {"title": "t", "description": "d", "category": "other",
                                                         "origin": "internal", "branch": "central"})
    check(denied.is_error and error_of(denied).get("error_code") == "AUTHZ_INSUFFICIENT_SCOPE", "reader cannot create_incident",
          error_of(denied).get("required_scope", ""))
    agent_read = await call(url, agent, "get_incident", {"incident_id": iid})
    check(not agent_read.is_error, "agent token (incidents:read) can get_incident")
    agent_write = await call(url, agent, "update_incident_status", {"incident_id": iid, "status": "discarded"})
    check(agent_write.is_error and error_of(agent_write).get("error_code") == "AUTHZ_INSUFFICIENT_SCOPE", "agent cannot update status")
    agent_inv = await call(url, agent, "query_inventory", {"action": "list"})
    check(agent_inv.is_error and error_of(agent_inv).get("error_code") == "AUTHZ_INSUFFICIENT_SCOPE", "agent cannot read inventory")

    failed = [name for ok, name, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mcp", default="http://localhost:8765/mcp")
    parser.add_argument("--issuer", default="http://localhost:8080/realms/nexova")
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.mcp, args.issuer.rstrip("/"))))
