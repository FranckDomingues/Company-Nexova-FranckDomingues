"""OAuth with MCP Auth (`mcpauth`, resource-server mode). FastMCP's own auth layer is NOT used.

- Protected Resource Metadata (RFC 9728) at /.well-known/oauth-protected-resource/mcp: which authorization server
  (Keycloak realm `nexova`) issues tokens for this resource, and which scopes exist.
- Every request to /mcp — initialize, tools/list, tools/call — must carry a valid bearer JWT: signature checked
  against the issuer's JWKS, issuer = OAUTH_ISSUER, audience = MCP_RESOURCE_URL. Otherwise MCP Auth answers 401
  with WWW-Authenticate before FastMCP sees the message, so an unauthenticated client cannot even list tools.
- Least privilege per tool: each tool requires its own scope (TOOL_SCOPES); a valid token without it gets
  AUTHZ_INSUFFICIENT_SCOPE. No scope allows writing inventory: `inventory:write` does not exist.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from mcpauth import MCPAuth
from mcpauth.config import AuthServerConfig, AuthServerType
from mcpauth.types import AuthInfo, ResourceServerConfig, ResourceServerMetadata
from mcpauth.utils import fetch_server_config, fetch_server_config_by_well_known_url
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from . import errors

SCOPES = {
    "incidents:read": "Read Incident Manager tickets (get_incident, list_incidents)",
    "incidents:write": "Create tickets and move them through the lifecycle (create_incident, update_incident_status)",
    "inventory:read": "Read the inventory (query_inventory). There is no inventory write scope.",
}
TOOL_SCOPES = {
    "get_incident": "incidents:read",
    "list_incidents": "incidents:read",
    "create_incident": "incidents:write",
    "update_incident_status": "incidents:write",
    "query_inventory": "inventory:read",
}

access_log = logging.getLogger("nexova.mcp.access")


def discover_auth_server(issuer: str, discovery_base: str | None = None) -> AuthServerConfig:
    """OIDC discovery of the authorization server (issuer, jwks_uri, endpoints). Called once at start-up.

    `discovery_base` (OAUTH_DISCOVERY_URL) is the same realm under an internal address, for when the public issuer
    URL does not resolve where this server runs (Docker Compose: tokens say http://localhost:8080/..., the container
    reaches Keycloak at http://keycloak:8080/...). The document must still name `issuer`, or start-up fails."""
    if not discovery_base or discovery_base.rstrip("/") == issuer.rstrip("/"):
        return fetch_server_config(issuer, AuthServerType.OIDC)
    config = fetch_server_config_by_well_known_url(
        discovery_base.rstrip("/") + "/.well-known/openid-configuration", AuthServerType.OIDC)
    if config.metadata.issuer.rstrip("/") != issuer.rstrip("/"):
        raise RuntimeError(f"OAUTH_DISCOVERY_URL serves issuer {config.metadata.issuer!r}, expected OAUTH_ISSUER {issuer!r}")
    return config


def build_mcp_auth(resource: str, auth_server: AuthServerConfig) -> MCPAuth:
    return MCPAuth(protected_resources=ResourceServerConfig(metadata=ResourceServerMetadata(
        resource=resource,
        authorization_servers=[auth_server],
        scopes_supported=list(SCOPES),
        bearer_methods_supported=["header"],
        resource_name="Nexova company tools (Incident Manager + read-only inventory)",
        resource_documentation="https://github.com/FranckDomingues/Company-Nexova-FranckDomingues/tree/main/mcps/company-tools",
    )))


class AuthInfoToState(BaseHTTPMiddleware):
    """Runs after MCP Auth accepted the token: copies its AuthInfo into request.state so tools (which read the
    request through FastMCP's get_http_request()) see the identity of *this* request."""

    def __init__(self, app, mcp_auth: MCPAuth):
        super().__init__(app)
        self._mcp_auth = mcp_auth

    async def dispatch(self, request: Request, call_next):
        request.state.auth_info = self._mcp_auth.auth_info
        return await call_next(request)


class LogRejectedRequests(BaseHTTPMiddleware):
    """Traceability of requests MCP Auth rejected (no tool ran, so the invocation log does not see them)."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        if response.status_code in (401, 403):
            access_log.info(json.dumps({"event": "auth_rejected", "path": request.url.path, "status": response.status_code,
                                        "www_authenticate": response.headers.get("www-authenticate", "")[:300]}))
        return response


def current_auth_info() -> AuthInfo | None:
    from fastmcp.server.dependencies import get_http_request
    try:
        return getattr(get_http_request().state, "auth_info", None)
    except RuntimeError:
        return None


def require_scope(tool: str) -> AuthInfo:
    """The tool's scope must be in the token; raise AUTHZ_INSUFFICIENT_SCOPE otherwise."""
    scope = TOOL_SCOPES[tool]
    info = current_auth_info()
    granted = list(info.scopes) if info else []
    if info is None or scope not in granted:
        raise errors.CompanyToolError(errors.AUTHZ_INSUFFICIENT_SCOPE, f"This tool requires the scope '{scope}'.", tool,
                                      required_scope=scope, granted_scopes=granted)
    return info


def client_of(info: AuthInfo | None) -> dict[str, Any]:
    if info is None:
        return {"client_id": None, "subject": None}
    return {"client_id": info.client_id, "subject": info.subject}
