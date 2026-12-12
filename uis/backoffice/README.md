# Nexova backoffice — Supplier directory

This is the internal lightweight backoffice page for managing the Nexova supplier directory. It uses the existing monorepo's vanilla HTML/JavaScript conventions and Tailwind CDN styling.

## Run locally

1. In `services/api`, run `uv run seed` to load the briefing's initial directory, then `uv run uvicorn app.main:app --reload`.
2. Serve the backoffice with its server: `cd uis/backoffice/inventory && npm ci && npm run build && npm run serve`.
3. Open `http://127.0.0.1:5500/backoffice/`. For a different API URL, start the server with `NEXOVA_API_URL=http://host:port`.

**Authentication (AUTH-02):** this is a private page. Without a valid session it redirects to
`/backoffice/login`. The token (`localStorage`, key `nexova.auth.token`) is validated with `GET /auth/me`
before the directory is shown, and every request sends `Authorization: Bearer`. The supplier API requires the
`manager` or `admin` role. Other accounts see a permissions message (HTTP 403) and stay signed in, while an HTTP 401
signs the user out.

API CORS origins can be adjusted using the comma-separated `API_ALLOWED_ORIGINS` environment variable. The database file path can be overridden with `SUPPLIER_DB_PATH`.

The directory supports country/category filters, supplier creation, rate updates and status changes. The existing public `uis/website` remains untouched.

## Incident analysis dashboard (`incidents-analysis/`)

Dependency-free page from the incident-analysis milestone, now under `uis/backoffice/incidents-analysis/` (it used to be the backoffice root). It uploads the chosen CSV only to the local API (`POST /api/incidents/analyze`) and downloads aggregate rows from `GET /api/incidents/results/export?analysis_id=…` as `results.csv`; it renders only aggregates returned by the backend. The analyzer itself is `scripts/analyze.py` (tests in `scripts/tests/`).

```sh
cd services/api && uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
python -m http.server 5500 --bind 127.0.0.1 --directory uis/backoffice   # → http://127.0.0.1:5500/incidents-analysis/
```

Select `incidents-analysis/incidents-nexova.csv`. Async loading/error/retry regressions (EH-01): `node uis/backoffice/incidents-analysis/tests/dashboard.test.js`; API errors on these endpoints use the sanitized `{"error": {"code", "message"}}` shape. In Codespaces the page maps its `-5500` host to `-8000` and the API allows exactly that origin with credentials. The in-memory result store has no per-user authorization; it is a demo, not production-ready.

## Centralized incident manager (`incidents/`)

Framework-free operations UI (overview, filtered queue, validated registration form) for the incident CRUD API (`/api/incidents`). It calls `http://127.0.0.1:8000/api` by default (override with `window.NEXOVA_API_URL` or `?api=`). Details and interaction tests: [incidents/README.md](incidents/README.md) (`cd uis/backoffice/incidents && npm ci && npm test`).
