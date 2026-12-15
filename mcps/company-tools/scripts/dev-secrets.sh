#!/bin/sh
# Writes random development credentials for the local Keycloak realm into the root .env (git-ignored), once.
# Existing values are kept. Nothing is printed. Usage: sh mcps/company-tools/scripts/dev-secrets.sh
set -eu
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
ENV_FILE="${ENV_FILE:-$ROOT/.env}"
touch "$ENV_FILE"
for name in KC_BOOTSTRAP_ADMIN_PASSWORD KC_AGENT_CLIENT_SECRET KC_TESTER_CLIENT_SECRET KC_READER_CLIENT_SECRET KC_DEMO_USER_PASSWORD; do
  if ! grep -q "^$name=." "$ENV_FILE"; then
    sed -i.bak "/^$name=/d" "$ENV_FILE" && rm -f "$ENV_FILE.bak"
    printf '%s=%s\n' "$name" "$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')" >> "$ENV_FILE"
  fi
done
echo "Keycloak development credentials present in .env (values not shown)."
