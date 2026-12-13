#!/bin/sh
# Production: refuse to start without a real signing key (unlike the development entrypoint,
# no random fallback, so sessions survive restarts and a missing secret is caught at once).
set -e
if [ "${#JWT_SECRET_KEY}" -lt 32 ]; then
  echo "[nexova-api] JWT_SECRET_KEY must be set (>= 32 characters) in the production .env" >&2
  exit 1
fi
exec "$@"
