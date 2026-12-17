"""Nexova company-tools MCP server: FastMCP over Streamable HTTP, OAuth via MCP Auth.

Why Streamable HTTP and not stdio: the server is consumed by several remote clients — the LangGraph agent inside
the API process, MCP Playground from the browser, future partners — and remote clients need a network transport.
With stdio the client launches the server as a child process, so there is no bearer token to check: the trust
boundary would be the machine. Over HTTP the MCP authorization spec applies (OAuth 2.1 resource server + Protected
Resource Metadata), which is what MCP Auth implements. The server runs stateless (one transport per request), so
each tool call sees the token of its own HTTP request.

Run:  uv run python -m company_tools.server     (env: see config.Settings)
"""

from __future__ import annotations

import json
import logging
import time
from typing import Annotated, Any

import uvicorn
from fastmcp import FastMCP
from fastmcp.exceptions import ValidationError as FastMCPValidationError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError
from starlette.applications import Starlette
from starlette.middleware import Middleware as StarletteMiddleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from . import auth, errors
from .config import Settings
from .models import (READ_ACTIONS, TRANSITIONS, Branch, Incident, IncidentCategory, IncidentList, IncidentOrigin,
                     IncidentStatus, InventoryAction, InventoryCategory, InventoryItem, InventoryResult, Office)
from .nexova_api import IncidentsApi, InventoryApi, UpstreamFailure

invocation_log = logging.getLogger("nexova.mcp.invocations")

INSTRUCTIONS = """Nexova company tools. Nexova is a talent-and-services company (Valencia, Spain + Miami, Florida)
with three business lines: executive headhunting, customer-support outsourcing and corporate training.

Tools:
- get_incident / list_incidents (scope incidents:read): read tickets of the Incident Manager.
- create_incident / update_incident_status (scope incidents:write): open a ticket and move it through its lifecycle
  open → in_progress → resolved, or open|in_progress → discarded. resolved and discarded are final.
- query_inventory (scope inventory:read): READ-ONLY view of training kits, certifications and onboarding equipment
  per office. Stock changes only through inbound/outbound orders in the backoffice; any write attempt through this
  server is rejected with INVENTORY_WRITE_FORBIDDEN.
Errors come back as JSON with an error_code (see each tool's description)."""

ID = Annotated[int, Field(ge=1, description="Ticket id in the Incident Manager (the `id` field of a ticket)")]


def _incident_out(data: dict[str, Any]) -> Incident:
    return Incident.model_validate({**data, "allowed_next_status": list(TRANSITIONS[data["status"]])})


def _inventory_out(data: dict[str, Any]) -> InventoryItem:
    return InventoryItem.model_validate({**data, "below_min_stock": data["current_stock"] <= data["min_stock"]})


def _upstream(tool: str, exc: UpstreamFailure) -> errors.CompanyToolError:
    return errors.CompanyToolError(exc.code, exc.message, tool, upstream_status=exc.status)


class InvocationLog(Middleware):
    """One structured log line per tool call: tool, client, result, duration. Also turns an argument that does not
    match the input schema into VALIDATION_ERROR (FastMCP validates before the tool function runs)."""

    async def on_call_tool(self, context: MiddlewareContext, call_next):
        tool = context.message.name
        started = time.perf_counter()
        client = auth.client_of(auth.current_auth_info())
        result, detail = "ok", None
        try:
            return await call_next(context)
        except errors.CompanyToolError as exc:
            result = exc.code
            raise
        except (ValidationError, FastMCPValidationError) as exc:
            result = errors.VALIDATION_ERROR
            cause = exc if isinstance(exc, ValidationError) else exc.__cause__
            fields = ([{"field": ".".join(str(p) for p in e["loc"]), "problem": e["msg"]} for e in cause.errors()]
                      if isinstance(cause, ValidationError) else [{"field": None, "problem": str(exc)[:300]}])
            detail = fields
            raise errors.CompanyToolError(errors.VALIDATION_ERROR, "The arguments do not match the tool's input schema.",
                                          tool, fields=fields) from exc
        except Exception as exc:
            result = f"unexpected:{type(exc).__name__}"
            raise
        finally:
            invocation_log.info(json.dumps({
                "event": "tool_call", "tool": tool, **client, "result": result,
                "arguments": sorted((context.message.arguments or {}).keys()), "detail": detail,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1)}, ensure_ascii=False, default=str))


def build_server(incidents: IncidentsApi, inventory: InventoryApi) -> FastMCP:
    mcp = FastMCP(name="nexova-company-tools", instructions=INSTRUCTIONS)
    mcp.add_middleware(InvocationLog())

    # ------------------------------------------------------------------------ tickets
    @mcp.tool(name="get_incident", annotations=ToolAnnotations(title="Get ticket status", readOnlyHint=True,
                                                               idempotentHint=True, openWorldHint=False),
              description="Get one Incident Manager ticket by id: status, category, origin, branch, dates and the "
                          "statuses it can move to next. Scope: incidents:read. "
                          "Errors: INCIDENT_NOT_FOUND, AUTHZ_INSUFFICIENT_SCOPE, VALIDATION_ERROR, UPSTREAM_UNAVAILABLE.")
    async def get_incident(incident_id: ID) -> Incident:
        auth.require_scope("get_incident")
        try:
            data = await incidents.get(incident_id)
        except UpstreamFailure as exc:
            raise _upstream("get_incident", exc) from exc
        if data is None:
            raise errors.CompanyToolError(errors.INCIDENT_NOT_FOUND, f"There is no ticket #{incident_id}.", "get_incident",
                                          incident_id=incident_id)
        return _incident_out(data)

    @mcp.tool(name="list_incidents", annotations=ToolAnnotations(title="Search tickets", readOnlyHint=True,
                                                                 idempotentHint=True, openWorldHint=False),
              description="List Incident Manager tickets, newest first, optionally filtered by status, category, origin "
                          "and branch (exact values). Returns at most `limit` rows plus total_matches. Scope: "
                          "incidents:read. Errors: AUTHZ_INSUFFICIENT_SCOPE, VALIDATION_ERROR, UPSTREAM_UNAVAILABLE.")
    async def list_incidents(
        status: Annotated[IncidentStatus | None, Field(description="Lifecycle status")] = None,
        category: Annotated[IncidentCategory | None, Field(description="Ticket category")] = None,
        origin: Annotated[IncidentOrigin | None, Field(description="Who reported it")] = None,
        branch: Annotated[Branch | None, Field(description="Nexova office or unit")] = None,
        limit: Annotated[int, Field(ge=1, le=50, description="Maximum rows returned")] = 20,
    ) -> IncidentList:
        auth.require_scope("list_incidents")
        filters = {k: v for k, v in (("status", status), ("category", category), ("origin", origin), ("branch", branch)) if v}
        try:
            rows = await incidents.list(filters)
        except UpstreamFailure as exc:
            raise _upstream("list_incidents", exc) from exc
        return IncidentList.model_validate({"incidents": rows[:limit], "total_matches": len(rows)})

    @mcp.tool(name="create_incident", annotations=ToolAnnotations(title="Open a ticket", readOnlyHint=False,
                                                                  destructiveHint=False, idempotentHint=False,
                                                                  openWorldHint=False),
              description="Open a new Incident Manager ticket (status starts as 'open'). Scope: incidents:write. "
                          "Errors: AUTHZ_INSUFFICIENT_SCOPE, VALIDATION_ERROR, UPSTREAM_ERROR, UPSTREAM_UNAVAILABLE.")
    async def create_incident(
        title: Annotated[str, Field(min_length=1, max_length=120, description="Short summary")],
        description: Annotated[str, Field(min_length=1, max_length=4000, description="What happened")],
        category: Annotated[IncidentCategory, Field(description="Ticket category")],
        origin: Annotated[IncidentOrigin, Field(description="customer, branch or internal")],
        branch: Annotated[Branch, Field(description="Nexova office or unit affected")],
    ) -> Incident:
        auth.require_scope("create_incident")
        if not title.strip() or not description.strip():
            raise errors.CompanyToolError(errors.VALIDATION_ERROR, "title and description cannot be blank.",
                                          "create_incident")
        payload = {"title": title.strip(), "description": description.strip(), "category": category, "origin": origin,
                   "branch": branch}
        try:
            data = await incidents.create(payload)
        except UpstreamFailure as exc:
            raise _upstream("create_incident", exc) from exc
        return _incident_out(data)

    @mcp.tool(name="update_incident_status", annotations=ToolAnnotations(title="Move a ticket through its lifecycle",
                                                                         readOnlyHint=False, destructiveHint=False,
                                                                         idempotentHint=False, openWorldHint=False),
              description="Change a ticket's status through the Incident Manager lifecycle endpoint "
                          "(PATCH /api/incidents/{id}/status). Allowed: open → in_progress | discarded; "
                          "in_progress → resolved | discarded; resolved and discarded are final. Scope: incidents:write. "
                          "Errors: INCIDENT_NOT_FOUND, INVALID_STATUS_TRANSITION (with allowed_next_status), "
                          "AUTHZ_INSUFFICIENT_SCOPE, VALIDATION_ERROR, UPSTREAM_UNAVAILABLE.")
    async def update_incident_status(
        incident_id: ID,
        status: Annotated[IncidentStatus, Field(description="The new status")],
    ) -> Incident:
        auth.require_scope("update_incident_status")
        try:
            code, body = await incidents.update_status(incident_id, status)
            if code == 400:
                current = await incidents.get(incident_id)
        except UpstreamFailure as exc:
            raise _upstream("update_incident_status", exc) from exc
        if code == 404:
            raise errors.CompanyToolError(errors.INCIDENT_NOT_FOUND, f"There is no ticket #{incident_id}.",
                                          "update_incident_status", incident_id=incident_id)
        if code == 400:
            now = current["status"] if current else None
            raise errors.CompanyToolError(errors.INVALID_STATUS_TRANSITION,
                                          f"Ticket #{incident_id} cannot move from '{now}' to '{status}'.",
                                          "update_incident_status", incident_id=incident_id, current_status=now,
                                          requested_status=status,
                                          allowed_next_status=list(TRANSITIONS.get(now, ())) if now else [])
        return _incident_out(body)

    # ------------------------------------------------------------------------ inventory (read only)
    @mcp.tool(name="query_inventory", annotations=ToolAnnotations(title="Query inventory (read-only)", readOnlyHint=True,
                                                                  idempotentHint=True, openWorldHint=False),
              description="READ-ONLY inventory query: training kits, certifications and onboarding equipment with current "
                          "stock per office. action='list' (filters: office, category, sku, below_min_stock) or "
                          "action='get' (asset_id or sku). The write actions 'create', 'update', 'delete' and "
                          "'adjust_stock', and any fields in `changes`, are always rejected with "
                          "INVENTORY_WRITE_FORBIDDEN: stock only changes through inbound/outbound orders in the backoffice. "
                          "Scope: inventory:read. Errors: INVENTORY_WRITE_FORBIDDEN, INVENTORY_ITEM_NOT_FOUND, "
                          "AUTHZ_INSUFFICIENT_SCOPE, VALIDATION_ERROR, UPSTREAM_UNAVAILABLE.")
    async def query_inventory(
        action: Annotated[InventoryAction, Field(description="'list' or 'get'. Write actions are rejected.")] = "list",
        asset_id: Annotated[int | None, Field(ge=1, description="Product id (action='get')")] = None,
        sku: Annotated[str | None, Field(max_length=80, description="Exact SKU")] = None,
        office: Annotated[Office | None, Field(description="Valencia (EUR) or Miami (USD)")] = None,
        category: Annotated[InventoryCategory | None, Field(description="Product category")] = None,
        below_min_stock: Annotated[bool, Field(description="Only products at or below their minimum stock")] = False,
        changes: Annotated[dict[str, Any] | None, Field(
            description="Never applied. Empty objects are ignored. Any field triggers INVENTORY_WRITE_FORBIDDEN.")] = None,
    ) -> InventoryResult:
        auth.require_scope("query_inventory")
        # MCP Playground sends {} for an untouched optional object. Only reads can omit changes.
        if action not in READ_ACTIONS or changes:
            raise errors.CompanyToolError(
                errors.INVENTORY_WRITE_FORBIDDEN,
                "The inventory tool is read-only. Stock changes are recorded as inbound/outbound orders in the backoffice.",
                "query_inventory", attempted_action=action, attempted_fields=sorted((changes or {}).keys()))
        try:
            if action == "get":
                if asset_id is None and not sku:
                    raise errors.CompanyToolError(errors.VALIDATION_ERROR, "action='get' needs asset_id or sku.",
                                                  "query_inventory")
                if asset_id is not None:
                    found = await inventory.product(asset_id)
                    rows = [found] if found and (not sku or found["sku"] == sku) else []
                else:
                    rows = [p for p in await inventory.products() if p["sku"] == sku]
                if not rows:
                    raise errors.CompanyToolError(errors.INVENTORY_ITEM_NOT_FOUND, "No product matches.", "query_inventory",
                                                  asset_id=asset_id, sku=sku)
            else:
                rows = await inventory.products()
        except UpstreamFailure as exc:
            raise _upstream("query_inventory", exc) from exc
        items = [_inventory_out(r) for r in rows]
        if action == "list":
            items = [i for i in items if (not office or i.office == office) and (not category or i.category == category)
                     and (not sku or i.sku == sku) and (not below_min_stock or i.below_min_stock)]
        return InventoryResult(items=items, total_matches=len(items))

    return mcp


def create_app(settings: Settings, auth_server=None, incidents_transport=None, inventory_transport=None) -> Starlette:
    """The ASGI app: PRM (public) + /mcp (bearer JWT via MCP Auth). auth_server: injected in tests, discovered otherwise."""
    auth_server = auth_server or auth.discover_auth_server(settings.oauth_issuer, settings.oauth_discovery_url)
    mcp_auth = auth.build_mcp_auth(settings.resource_url, auth_server)
    incidents = IncidentsApi(settings.nexova_api_url, settings.api_timeout, incidents_transport)
    inventory = InventoryApi(settings.nexova_api_url, settings.api_timeout, inventory_transport)
    mcp = build_server(incidents, inventory)
    mcp_app = mcp.http_app(
        path="/mcp", stateless_http=True, json_response=True,
        allowed_hosts=settings.allowed_hosts or None,
        host_origin_protection=bool(settings.allowed_hosts),
        middleware=[
            StarletteMiddleware(mcp_auth.bearer_auth_middleware("jwt", resource=settings.resource_url,
                                                                audience=settings.resource_url)),
            StarletteMiddleware(auth.AuthInfoToState, mcp_auth=mcp_auth),
        ])

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    prm_routes = mcp_auth.resource_metadata_router().routes      # /.well-known/oauth-protected-resource/mcp, no auth
    app = Starlette(
        routes=[Route("/health", health), *prm_routes, Mount("/", app=mcp_app)],
        middleware=[StarletteMiddleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
                                        allow_headers=["Authorization", "Content-Type", "Mcp-Session-Id", "Mcp-Protocol-Version"],
                                        expose_headers=["Mcp-Session-Id", "WWW-Authenticate"]),
                    StarletteMiddleware(auth.LogRejectedRequests)],
        lifespan=mcp_app.lifespan,
    )
    return app


def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, proxy_headers=True,
                forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
