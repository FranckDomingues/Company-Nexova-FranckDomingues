"""Fake MCP server for the agent tests (task 23): the tools `langchain-mcp-adapters` would load from mcps/company-tools,
as real LangChain tools with the same output format (content + artifact with structured_content) and the same
errors (ToolException whose text is the server's JSON error). The real server, with OAuth, is tested in
mcps/company-tools/tests and end to end in docs/evidence/ai-eng-mcp-company-tools/.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import httpx
from langchain_core.tools import StructuredTool, ToolException

TICKETS = [
    {"id": 14, "title": "Queja por retraso en la terna", "category": "client_complaint", "status": "open", "origin": "customer",
     "branch": "miami_office", "created_at": "2026-12-12T10:00:00Z"},
    {"id": 13, "title": "Factura duplicada", "category": "process_error", "status": "open", "origin": "internal",
     "branch": "miami_office", "created_at": "2026-12-11T10:00:00Z"},
    {"id": 12, "title": "Candidato no se presentó", "category": "candidate_issue", "status": "in_progress", "origin": "customer",
     "branch": "valencia_operations", "created_at": "2026-12-10T09:00:00Z"},
]
DETAIL = {**TICKETS[2], "description": "El candidato no acudió a la entrevista final.", "updated_at": "2026-12-12T16:30:00Z",
          "allowed_next_status": ["resolved", "discarded"]}


class FakeMcpServer:
    """modes: ok · down (cannot connect) · unauthorized (401 from MCP Auth) · timeout · garbage · tool_error."""

    def __init__(self, mode: str = "ok"):
        self.mode = mode
        self.calls: list[tuple[str, dict]] = []
        self.sessions = 0

    def _error(self, code, message, tool):
        raise ToolException(json.dumps({"error_code": code, "message": message, "tool": tool}))

    async def _get_incident(self, incident_id: int):
        self.calls.append(("get_incident", {"incident_id": incident_id}))
        if self.mode == "timeout":
            await asyncio.sleep(30)
        if self.mode == "tool_error":
            self._error("UPSTREAM_UNAVAILABLE", "Nexova API unreachable", "get_incident")
        if self.mode == "garbage":
            return "ok", {"structured_content": {"unexpected": True}}
        if incident_id == 12:
            return json.dumps(DETAIL), {"structured_content": DETAIL}
        self._error("INCIDENT_NOT_FOUND", f"There is no ticket #{incident_id}.", "get_incident")

    async def _list_incidents(self, status=None, category=None, origin=None, branch=None, limit=20):
        args = {k: v for k, v in (("status", status), ("category", category), ("origin", origin), ("branch", branch),
                                  ("limit", limit)) if v is not None}
        self.calls.append(("list_incidents", args))
        rows = [t for t in TICKETS if all(t[k] == v for k, v in args.items() if k != "limit")]
        body = {"incidents": rows[:limit], "total_matches": len(rows)}
        return json.dumps(body), {"structured_content": body}

    def tools(self):
        return {
            "get_incident": StructuredTool.from_function(coroutine=self._get_incident, name="get_incident",
                                                         description="Get one ticket", response_format="content_and_artifact"),
            "list_incidents": StructuredTool.from_function(coroutine=self._list_incidents, name="list_incidents",
                                                           description="List tickets", response_format="content_and_artifact"),
        }

    @asynccontextmanager
    async def loader(self):
        self.sessions += 1
        if self.mode == "down":
            raise BaseExceptionGroup("unhandled errors in a TaskGroup", [httpx.ConnectError("All connection attempts failed")])
        if self.mode == "unauthorized":
            request = httpx.Request("POST", "http://mcp.test/mcp")
            raise httpx.HTTPStatusError("401 Unauthorized", request=request, response=httpx.Response(401, request=request))
        try:
            yield self.tools()
        except Exception as exc:
            # Like the real streamable-HTTP session: anything raised inside it leaves wrapped by its anyio task group
            # (found in the live run: a not-found ticket must not turn into "unavailable").
            raise BaseExceptionGroup("unhandled errors in a TaskGroup", [exc]) from None


def mcp_tool(server: FakeMcpServer, **kwargs):
    import sys
    module = sys.modules["nexova_agent.tools.incidents"]
    return module.McpIncidentsTool(server_url="http://mcp.test/mcp", tool_loader=server.loader, **kwargs)
