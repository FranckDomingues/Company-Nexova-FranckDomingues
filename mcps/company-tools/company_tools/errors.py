"""Error codes of the MCP server. Every failure has its own code; none is a generic "error".

Transport (HTTP, before any MCP message is processed; produced by MCP Auth, RFC 6750 / RFC 9728):
  401  error=missing_auth_header         no Authorization header
  401  error=invalid_auth_header_format  Authorization is not "Bearer <token>"
  401  error=invalid_token               bad signature, expired, malformed, unknown key
  401  error=invalid_issuer              token from another authorization server
  401  error=invalid_audience            token issued for another resource (aud ≠ this MCP server)
  Every 401 carries WWW-Authenticate: Bearer error=…, resource_metadata="…/.well-known/oauth-protected-resource/mcp".

Tool (MCP result with isError=true; the text is JSON {"error_code", "message", "tool", ...}):
  AUTHZ_INSUFFICIENT_SCOPE   valid token, but without the scope this tool needs (least privilege)
  VALIDATION_ERROR           arguments do not match the tool's input schema
  INVENTORY_WRITE_FORBIDDEN  any write attempt on the read-only inventory tool
  INCIDENT_NOT_FOUND         no ticket with that id
  INVALID_STATUS_TRANSITION  the lifecycle does not allow that status change (includes allowed_next_status)
  INVENTORY_ITEM_NOT_FOUND   no product with that id/sku
  UPSTREAM_UNAVAILABLE       the Nexova API did not answer (timeout, connection refused, 5xx)
  UPSTREAM_ERROR             the Nexova API answered with an unexpected status
"""

from __future__ import annotations

import json
from typing import Any

from fastmcp.exceptions import ToolError

AUTHZ_INSUFFICIENT_SCOPE = "AUTHZ_INSUFFICIENT_SCOPE"
VALIDATION_ERROR = "VALIDATION_ERROR"
INVENTORY_WRITE_FORBIDDEN = "INVENTORY_WRITE_FORBIDDEN"
INCIDENT_NOT_FOUND = "INCIDENT_NOT_FOUND"
INVALID_STATUS_TRANSITION = "INVALID_STATUS_TRANSITION"
INVENTORY_ITEM_NOT_FOUND = "INVENTORY_ITEM_NOT_FOUND"
UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
UPSTREAM_ERROR = "UPSTREAM_ERROR"

TOOL_ERROR_CODES = (AUTHZ_INSUFFICIENT_SCOPE, VALIDATION_ERROR, INVENTORY_WRITE_FORBIDDEN, INCIDENT_NOT_FOUND,
                    INVALID_STATUS_TRANSITION, INVENTORY_ITEM_NOT_FOUND, UPSTREAM_UNAVAILABLE, UPSTREAM_ERROR)


class CompanyToolError(ToolError):
    """A ToolError whose message is a JSON object with a stable error_code (FastMCP returns it with isError=true)."""

    def __init__(self, code: str, message: str, tool: str, **details: Any):
        self.code = code
        self.payload = {"error_code": code, "message": message, "tool": tool, **details}
        super().__init__(json.dumps(self.payload, ensure_ascii=False))
