#!/bin/sh
# No secret lives in the image or in Git. If the root .env does not provide JWT_SECRET_KEY (fresh clone),
# generate a random one for this container run so `docker compose up` works with zero setup.
# Tokens then stop working after a restart; set JWT_SECRET_KEY in .env to keep sessions.
set -e
if [ "${#JWT_SECRET_KEY}" -lt 32 ]; then
  JWT_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
  export JWT_SECRET_KEY
  echo "[nexova-api] JWT_SECRET_KEY not set in .env: using a random per-run development secret." >&2
fi
mkdir -p /repo/services/api/data/compose
exec "$@"
