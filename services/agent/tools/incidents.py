"""Incident lookup tool of the agent — since task 23 an MCP client of mcps/company-tools (no direct HTTP anymore).

The `incident_lookup` node keeps its typed contract (IncidentLookupInput → IncidentLookupOutput, the field names and
enum values of services/api/app/incidents/models.py), so the planner, the routing and the answers are unchanged.
What changed is the path: the agent no longer calls the Incident Manager; it loads the MCP server's tools with
`langchain-mcp-adapters` and calls `get_incident` (one ticket) or `list_incidents` (filtered search).

    agent ── OAuth client credentials (Keycloak, client nexova-agent, scope incidents:read) ──► access token
    agent ── MCP Streamable HTTP + Bearer token ──► mcps/company-tools ──► GET /api/incidents[/{id}]

The task 22 tool that called GET /api/incidents directly was removed: there is a single path to the Incident Manager.
Least privilege: the agent's client only has `incidents:read`, so even a bug here could not create or change tickets.

- Timeout: TIMEOUT_SECONDS = 6.0 for the whole lookup (token + MCP session + call); MCP_TOOL_TIMEOUT_SECONDS overrides.
- Fallback: MCP error INCIDENT_NOT_FOUND → "not_found"; any other tool error, an auth failure, a timeout or an
  unreachable server → "unavailable" (the agent says it could not confirm the ticket; it never invents a status).
- Configuration (environment, never hard-coded): MCP_SERVER_URL, OAUTH_ISSUER (or AGENT_OAUTH_TOKEN_URL),
  AGENT_OAUTH_CLIENT_ID (default nexova-agent), AGENT_OAUTH_CLIENT_SECRET (falls back to KC_AGENT_CLIENT_SECRET).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, AsyncContextManager, AsyncIterator, Callable, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger("nexova.agent.tools.incidents")

TIMEOUT_SECONDS = 6.0
DEFAULT_MCP_URL = "http://127.0.0.1:8765/mcp"
DEFAULT_ISSUER = "http://localhost:8080/realms/nexova"
DEFAULT_CLIENT_ID = "nexova-agent"
SERVER_NAME = "company_tools"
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
    incident_id: int | None = Field(default=None, ge=1, description="Ticket id (MCP tool get_incident)")
    status: IncidentStatus | None = None
    category: IncidentCategory | None = None
    origin: IncidentOrigin | None = None
    branch: Branch | None = None
    limit: int = Field(default=5, ge=1, le=MAX_RESULTS, description="Max tickets returned for a filtered search")


class IncidentRecord(BaseModel):
    """A ticket as the MCP tools return it. description/updated_at only come with get_incident."""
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
    via: str = "mcp:company-tools"             # the only path to the Incident Manager (task 23)
    mcp_tool: str | None = None                # get_incident | list_incidents


class McpToolFailure(Exception):
    """The MCP tool answered with isError=true; `code` is the server's error_code (mcps/company-tools/errors.py)."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


class OAuthUnavailable(Exception):
    pass


class ClientCredentials:
    """OAuth 2.1 client-credentials token for the agent's own identity, cached until 30 s before it expires."""

    def __init__(self, token_url: str, client_id: str, client_secret: str, timeout: float = 3.0):
        self.token_url, self.client_id, self._secret, self.timeout = token_url, client_id, client_secret, timeout
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "ClientCredentials":
        issuer = os.environ.get("OAUTH_ISSUER", DEFAULT_ISSUER).rstrip("/")
        token_url = os.environ.get("AGENT_OAUTH_TOKEN_URL") or f"{issuer}/protocol/openid-connect/token"
        secret = os.environ.get("AGENT_OAUTH_CLIENT_SECRET") or os.environ.get("KC_AGENT_CLIENT_SECRET") or ""
        return cls(token_url, os.environ.get("AGENT_OAUTH_CLIENT_ID", DEFAULT_CLIENT_ID), secret)

    def token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._expires_at - 30:
                return self._token
            if not self._secret:
                raise OAuthUnavailable("agent OAuth client secret is not configured")
            try:
                response = httpx.post(self.token_url, timeout=self.timeout, data={
                    "grant_type": "client_credentials", "client_id": self.client_id, "client_secret": self._secret})
            except httpx.HTTPError as exc:
                raise OAuthUnavailable(f"token endpoint unreachable: {type(exc).__name__}") from exc
            if response.status_code != 200:
                raise OAuthUnavailable(f"token endpoint returned {response.status_code}")
            body = response.json()
            self._token, self._expires_at = body["access_token"], time.time() + float(body.get("expires_in", 60))
            return self._token


ToolLoader = Callable[[], AsyncContextManager[dict[str, Any]]]


class McpIncidentsTool:
    name = "incident_lookup"

    def __init__(self, server_url: str | None = None, credentials: ClientCredentials | None = None,
                 tool_loader: ToolLoader | None = None, timeout: float | None = None):
        self.server_url = server_url or os.environ.get("MCP_SERVER_URL") or DEFAULT_MCP_URL
        self.credentials = credentials
        self.timeout = float(timeout if timeout is not None else os.environ.get("MCP_TOOL_TIMEOUT_SECONDS", TIMEOUT_SECONDS))
        self._tool_loader = tool_loader or self._mcp_tools

    # -------------------------------------------------------------------- MCP session (langchain-mcp-adapters)
    @asynccontextmanager
    async def _mcp_tools(self) -> AsyncIterator[dict[str, Any]]:
        from langchain_mcp_adapters.client import MultiServerMCPClient
        from langchain_mcp_adapters.tools import load_mcp_tools

        credentials = self.credentials or ClientCredentials.from_env()
        token = await asyncio.to_thread(credentials.token)
        client = MultiServerMCPClient({SERVER_NAME: {
            "transport": "streamable_http", "url": self.server_url, "headers": {"Authorization": f"Bearer {token}"},
            "timeout": timedelta(seconds=self.timeout)}})
        async with client.session(SERVER_NAME) as session:
            tools = await load_mcp_tools(session, handle_tool_errors=False, server_name=SERVER_NAME)
            yield {tool.name: tool for tool in tools}

    async def _call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        from langchain_core.tools import ToolException

        # A tool error is recorded inside the session and raised after it closes: raised inside, the session's anyio
        # task group would wrap it in an ExceptionGroup and "ticket not found" would look like "server unreachable".
        failure: McpToolFailure | None = None
        async with self._tool_loader() as tools:
            if name not in tools:
                failure = McpToolFailure("TOOL_NOT_EXPOSED", f"the MCP server does not expose {name}")
            else:
                try:
                    message = await tools[name].ainvoke({"type": "tool_call", "id": f"call_{uuid.uuid4().hex[:12]}",
                                                         "name": name, "args": args})
                except ToolException as exc:
                    try:
                        payload = json.loads(str(exc))
                    except ValueError:
                        payload = {"error_code": "TOOL_ERROR", "message": str(exc)[:200]}
                    failure = McpToolFailure(payload.get("error_code", "TOOL_ERROR"), payload.get("message", ""))
        if failure is not None:
            raise failure
        artifact = getattr(message, "artifact", None) or {}
        structured = artifact.get("structured_content") if isinstance(artifact, dict) else getattr(artifact, "structured_content", None)
        if not isinstance(structured, dict):
            raise ValueError(f"{name} returned no structured content")
        return structured

    async def _lookup(self, request: IncidentLookupInput) -> IncidentLookupOutput:
        if request.incident_id is not None:
            try:
                ticket = await self._call("get_incident", {"incident_id": request.incident_id})
            except McpToolFailure as exc:
                if exc.code == "INCIDENT_NOT_FOUND":
                    return IncidentLookupOutput(status="not_found", mcp_tool="get_incident")
                raise
            return IncidentLookupOutput(status="ok", incidents=[IncidentRecord.model_validate(ticket)], total_matches=1,
                                        mcp_tool="get_incident")
        filters = {k: v for k, v in request.model_dump(include={"status", "category", "origin", "branch"}).items() if v}
        body = await self._call("list_incidents", {**filters, "limit": request.limit})
        return IncidentLookupOutput(status="ok", incidents=[IncidentRecord.model_validate(i) for i in body["incidents"]],
                                    total_matches=int(body["total_matches"]), mcp_tool="list_incidents")

    # -------------------------------------------------------------------- the node calls this (sync graph)
    def lookup(self, request: IncidentLookupInput) -> IncidentLookupOutput:
        started = time.perf_counter()
        tool = "get_incident" if request.incident_id is not None else "list_incidents"
        try:
            output = _run_sync(asyncio.wait_for(self._lookup(request), self.timeout))
        except (asyncio.TimeoutError, TimeoutError):
            output = IncidentLookupOutput(status="unavailable", error=f"timeout after {self.timeout:g} s", mcp_tool=tool)
        except McpToolFailure as exc:
            output = IncidentLookupOutput(status="unavailable", error=f"mcp tool error {exc}", mcp_tool=tool)
        except OAuthUnavailable as exc:
            output = IncidentLookupOutput(status="unavailable", error=f"oauth: {exc}", mcp_tool=tool)
        except (ValidationError, ValueError, KeyError) as exc:
            output = IncidentLookupOutput(status="unavailable", error=f"unexpected MCP response: {str(exc)[:200]}",
                                          mcp_tool=tool)
        except BaseException as exc:   # noqa: BLE001 - transport/session failures arrive as (groups of) exceptions
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            output = IncidentLookupOutput(status="unavailable", error=f"mcp unreachable: {_describe(exc)}", mcp_tool=tool)
        output.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        if output.status == "unavailable":
            logger.warning("incident_lookup unavailable: %s", output.error)
        return output


def _describe(exc: BaseException) -> str:
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return f"{type(exc).__name__}: {str(exc)[:200]}"


def _run_sync(coro):
    """Run a coroutine from the sync graph: directly, or in a helper thread if an event loop is already running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()
