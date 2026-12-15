"""OAUTH_DISCOVERY_URL: the realm read at an internal address (Docker Compose) must still announce OAUTH_ISSUER."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from company_tools.auth import discover_auth_server

PUBLIC_ISSUER = "http://localhost:8080/realms/nexova"


@pytest.fixture
def internal_realm():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}/realms/nexova"
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            doc = {"issuer": PUBLIC_ISSUER, "authorization_endpoint": f"{PUBLIC_ISSUER}/protocol/openid-connect/auth",
                   "token_endpoint": f"{base}/protocol/openid-connect/token", "jwks_uri": f"{base}/protocol/openid-connect/certs",
                   "response_types_supported": ["code"], "subject_types_supported": ["public"],
                   "id_token_signing_alg_values_supported": ["RS256"]}
            body = json.dumps(doc).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield base, seen
    server.shutdown()


def test_internal_discovery_keeps_the_public_issuer(internal_realm):
    base, seen = internal_realm
    config = discover_auth_server(PUBLIC_ISSUER, base)
    assert seen == ["/realms/nexova/.well-known/openid-configuration"]
    assert config.metadata.issuer == PUBLIC_ISSUER
    assert config.metadata.jwks_uri.startswith(base)          # keys fetched over the internal address


def test_internal_discovery_with_another_issuer_fails_at_start_up(internal_realm):
    base, _ = internal_realm
    with pytest.raises(RuntimeError, match="expected OAUTH_ISSUER"):
        discover_auth_server("http://elsewhere.test/realms/nexova", base)
