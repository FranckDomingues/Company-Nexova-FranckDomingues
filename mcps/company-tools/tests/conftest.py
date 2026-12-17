"""Test harness: the real server app on a real port, real MCP Auth verification, real HTTP.

- A local JWKS endpoint (http.server on a random port) publishes the public key of a test RSA key pair; tokens are
  signed with its private key, so MCP Auth's PyJWKClient fetches and verifies them exactly as with Keycloak.
- The Nexova API is an in-memory fake behind httpx.MockTransport that follows the real rules (POST 201, lifecycle
  400 on a forbidden transition, 404) — the live run against the real API is in docs/evidence/ai-eng-mcp-company-tools/.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from mcpauth.config import AuthorizationServerMetadata, AuthServerConfig, AuthServerType

from company_tools.config import Settings
from company_tools.models import TRANSITIONS
from company_tools.server import create_app

ISSUER = "http://issuer.test/realms/nexova"
KID = "test-key"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)    # not in the JWKS
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    jwk.update({"kid": KID, "use": "sig", "alg": "RS256"})
    body = json.dumps({"keys": [jwk]}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", free_port()), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"private": private, "other": other, "jwks_uri": f"http://127.0.0.1:{server.server_port}/certs"}
    server.shutdown()


class FakeNexovaApi:
    def __init__(self):
        now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc).isoformat()
        self.incidents = {
            1: {"id": 1, "title": "Retraso en la terna", "description": "El cliente espera la terna desde hace 9 semanas.",
                "category": "client_complaint", "status": "open", "origin": "customer", "branch": "miami_office",
                "created_at": now, "updated_at": now},
            2: {"id": 2, "title": "Factura duplicada", "description": "Horas facturadas dos veces.",
                "category": "process_error", "status": "in_progress", "origin": "internal", "branch": "valencia_operations",
                "created_at": now, "updated_at": now},
        }
        self.products = [
            {"id": 1, "name": "Kit de formación Excel", "sku": "KIT-XL-01", "category": "training_kit", "office": "Valencia",
             "programme_id": "excel-avanzado", "min_stock": 5, "currency": "EUR", "current_stock": 12},
            {"id": 2, "name": "Portátil onboarding", "sku": "ONB-LAP-02", "category": "onboarding_equipment",
             "office": "Miami", "programme_id": None, "min_stock": 3, "currency": "USD", "current_stock": 2},
        ]
        self.requests: list[tuple[str, str]] = []
        self.down = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        if self.down:
            raise httpx.ConnectError("connection refused")
        path, method = request.url.path, request.method
        if path == "/api/incidents" and method == "POST":
            body = json.loads(request.content)
            new_id = max(self.incidents) + 1
            now = datetime.now(timezone.utc).isoformat()
            self.incidents[new_id] = {"id": new_id, **body, "status": "open", "created_at": now, "updated_at": now}
            return httpx.Response(201, json=self.incidents[new_id])
        if path == "/api/incidents" and method == "GET":
            rows = sorted(self.incidents.values(), key=lambda r: r["id"], reverse=True)
            for key, value in request.url.params.items():
                rows = [r for r in rows if r[key] == value]
            return httpx.Response(200, json=[{k: v for k, v in r.items() if k not in ("description", "updated_at")} for r in rows])
        if path.startswith("/api/incidents/") and path.endswith("/status") and method == "PATCH":
            incident = self.incidents.get(int(path.split("/")[3]))
            if incident is None:
                return httpx.Response(404, json={"detail": "Incident not found."})
            new = json.loads(request.content)["status"]
            if new not in TRANSITIONS[incident["status"]]:
                return httpx.Response(400, json={"detail": "This status change is not allowed. Choose a valid next step."})
            incident.update(status=new, updated_at=datetime.now(timezone.utc).isoformat())
            return httpx.Response(200, json=incident)
        if path.startswith("/api/incidents/") and method == "GET":
            incident = self.incidents.get(int(path.split("/")[3]))
            return httpx.Response(200, json=incident) if incident else httpx.Response(404, json={"detail": "Incident not found."})
        if path == "/inventory/products" and method == "GET":
            return httpx.Response(200, json=self.products)
        if path.startswith("/inventory/products/") and method == "GET":
            found = [p for p in self.products if p["id"] == int(path.split("/")[3])]
            return httpx.Response(200, json=found[0]) if found else httpx.Response(404, json={"detail": "Not found"})
        return httpx.Response(405, json={"detail": "Method Not Allowed"})


@pytest.fixture
def server(keys, caplog):
    """A running MCP server; yields helpers to mint tokens and the fake API."""
    port = free_port()
    resource = f"http://127.0.0.1:{port}/mcp"
    api = FakeNexovaApi()
    auth_server = AuthServerConfig(type=AuthServerType.OIDC, metadata=AuthorizationServerMetadata(
        issuer=ISSUER, authorization_endpoint=f"{ISSUER}/protocol/openid-connect/auth",
        token_endpoint=f"{ISSUER}/protocol/openid-connect/token", jwks_uri=keys["jwks_uri"],
        response_types_supported=["code"], grant_types_supported=["authorization_code", "client_credentials"],
        code_challenge_methods_supported=["S256"]))
    transport = httpx.MockTransport(api.handler)
    app = create_app(Settings(nexova_api_url="http://nexova.test", oauth_issuer=ISSUER, resource_url=resource),
                     auth_server=auth_server, incidents_transport=transport, inventory_transport=transport)
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    uv = uvicorn.Server(config)
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if uv.started:
            break
        time.sleep(0.05)

    def token(scopes=("incidents:read", "incidents:write", "inventory:read"), *, key=None, iss=ISSUER, aud=resource,
              exp_in=300, client_id="nexova-agent"):
        now = int(time.time())
        claims = {"iss": iss, "aud": aud, "sub": f"service-account-{client_id}", "azp": client_id,
                  "scope": " ".join(scopes), "iat": now, "exp": now + exp_in}
        return jwt.encode(claims, key or keys["private"], algorithm="RS256", headers={"kid": KID})

    yield {"url": resource, "base": f"http://127.0.0.1:{port}", "token": token, "api": api}
    uv.should_exit = True
    thread.join(timeout=5)
