"""Configuration from environment variables. No secret is read here: the server only needs public values (the
issuer's discovery document and JWKS are public); tokens arrive with each request."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    nexova_api_url: str = "http://127.0.0.1:8000"   # NEXOVA_API_URL: the Nexova API (Incident Manager + inventory)
    oauth_issuer: str = "http://localhost:8080/realms/nexova"   # OAUTH_ISSUER: Keycloak realm (iss of the tokens)
    oauth_discovery_url: str | None = None           # OAUTH_DISCOVERY_URL: same realm at an internal address (optional)
    resource_url: str = "http://localhost:8765/mcp"  # MCP_RESOURCE_URL: this server's public URL = token audience
    host: str = "127.0.0.1"                          # MCP_HOST
    port: int = 8765                                 # MCP_PORT
    api_timeout: float = 5.0                         # NEXOVA_API_TIMEOUT_SECONDS
    allowed_hosts: list[str] = field(default_factory=list)   # MCP_ALLOWED_HOSTS (Host header check; empty = off)
    cors_origins: list[str] = field(default_factory=lambda: ["*"])   # MCP_CORS_ORIGINS (bearer auth, no cookies)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            nexova_api_url=os.environ.get("NEXOVA_API_URL", cls.nexova_api_url),
            oauth_issuer=os.environ.get("OAUTH_ISSUER", cls.oauth_issuer),
            oauth_discovery_url=os.environ.get("OAUTH_DISCOVERY_URL") or None,
            resource_url=os.environ.get("MCP_RESOURCE_URL", cls.resource_url),
            host=os.environ.get("MCP_HOST", cls.host),
            port=int(os.environ.get("MCP_PORT", cls.port)),
            api_timeout=float(os.environ.get("NEXOVA_API_TIMEOUT_SECONDS", cls.api_timeout)),
            allowed_hosts=_list("MCP_ALLOWED_HOSTS"),
            cors_origins=_list("MCP_CORS_ORIGINS", "*"),
        )
