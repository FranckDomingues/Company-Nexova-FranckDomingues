#!/usr/bin/env bash
# Task 23: the company-tools demo stack inside a GitHub Codespace (default image: Docker + Python), for the
# MCP Playground test. Local PostgreSQL with demo data (no Supabase), Keycloak from docker-compose.yml (profile mcp),
# the Nexova API and the MCP server with uv. Every credential is random, generated here into ~/.nexova-demo/demo.env
# (outside the repo) and never printed. Ports stay private: make 8765 (and 8080 for OAuth) public only for the test.
#
#   bash mcps/company-tools/scripts/codespace-demo.sh up      # start everything, print the public URLs
#   bash mcps/company-tools/scripts/codespace-demo.sh check   # live_check.py against the public URLs
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
cd "$ROOT"
: "${CODESPACE_NAME:?run this inside a GitHub Codespace}"
DOMAIN=${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-app.github.dev}
export KC_HOSTNAME="https://${CODESPACE_NAME}-8080.${DOMAIN}"
export MCP_RESOURCE_URL="https://${CODESPACE_NAME}-8765.${DOMAIN}/mcp"
export OAUTH_ISSUER="${KC_HOSTNAME}/realms/nexova"
STATE="$HOME/.nexova-demo"
mkdir -p "$STATE"
ENV_FILE="$STATE/demo.env" sh mcps/company-tools/scripts/dev-secrets.sh >/dev/null
grep -q '^PG_DEMO_PASSWORD=.' "$STATE/demo.env" ||
  printf 'PG_DEMO_PASSWORD=%s\n' "$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')" >> "$STATE/demo.env"
chmod 600 "$STATE/demo.env"
set -a; . "$STATE/demo.env"; set +a
command -v uv >/dev/null || { python3 -m pip install --quiet --user uv; export PATH="$HOME/.local/bin:$PATH"; }

wait_for() { for _ in $(seq 1 90); do curl -sf -o /dev/null "$1" && return 0; sleep 2; done; echo "timeout waiting for $1" >&2; return 1; }

up() {
  docker rm -f nexova-pg-demo >/dev/null 2>&1 || true
  docker run -d --name nexova-pg-demo -e POSTGRES_USER=nexova -e POSTGRES_PASSWORD="$PG_DEMO_PASSWORD" \
    -e POSTGRES_DB=nexova_demo -p 127.0.0.1:55433:5432 postgres:16 -c ssl=on \
    -c ssl_cert_file=/etc/ssl/certs/ssl-cert-snakeoil.pem -c ssl_key_file=/etc/ssl/private/ssl-cert-snakeoil.key >/dev/null
  docker compose --env-file .env.example --profile mcp up -d keycloak
  export DATABASE_URL="postgresql+psycopg://nexova:${PG_DEMO_PASSWORD}@127.0.0.1:55433/nexova_demo"
  (cd services/api && uv sync --frozen --quiet)
  for _ in $(seq 1 30); do docker exec nexova-pg-demo pg_isready -U nexova -d nexova_demo >/dev/null 2>&1 && break; sleep 1; done
  sleep 2
  (cd services/api && uv run python ../../mcps/company-tools/scripts/seed_demo_inventory.py)
  INCIDENTS_DATABASE_URL="sqlite:///$STATE/incidents.sqlite3" JWT_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" \
    nohup bash -c 'cd services/api && exec uv run uvicorn app.main:app --host 127.0.0.1 --port 8000' > "$STATE/api.log" 2>&1 &
  echo $! > "$STATE/api.pid"
  wait_for http://127.0.0.1:8000/health
  wait_for http://127.0.0.1:8080/realms/nexova/.well-known/openid-configuration
  (cd mcps/company-tools && uv sync --frozen --quiet)
  NEXOVA_API_URL=http://127.0.0.1:8000 OAUTH_DISCOVERY_URL=http://127.0.0.1:8080/realms/nexova MCP_HOST=127.0.0.1 MCP_PORT=8765 \
    nohup bash -c 'cd mcps/company-tools && exec uv run python -m company_tools.server' > "$STATE/mcp.log" 2>&1 &
  echo $! > "$STATE/mcp.pid"
  wait_for http://127.0.0.1:8765/health
  echo "MCP server   ${MCP_RESOURCE_URL}"
  echo "OAuth issuer ${OAUTH_ISSUER}"
  echo "Logs         $STATE/api.log  $STATE/mcp.log"
}

check() {
  (cd mcps/company-tools && uv run python scripts/live_check.py --mcp "$MCP_RESOURCE_URL" --issuer "$OAUTH_ISSUER")
}

"${1:-up}"
