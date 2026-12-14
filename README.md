# Nexova Solutions — company monorepo

Monorepo for **Nexova Solutions** (HR consulting and talent selection; Chile + Argentina) built across the
4Geeks Academy AI Engineering milestones. The company briefing is in [`CONTEXT.md`](./CONTEXT.md)
([español](./CONTEXT.es.md)).

_Spanish version: [README.es.md](./README.es.md)._

## What is in here

| Area | Path | What it does |
|---|---|---|
| Public website | [`uis/website/`](./uis/website/README.md) | Static corporate site + accessible interest form (Hito 1) |
| Backoffice | [`uis/backoffice/`](./uis/backoffice/README.md) | Internal tools behind one login (`NexovaAuth`, JWT) |
| · Supplier directory | `uis/backoffice/index.html`, `suppliers/` | CRUD of suppliers, rates and status (manager/admin) |
| · Inventory | [`uis/backoffice/inventory/`](./uis/backoffice/inventory/README.md) | Assets, inbound/outbound orders, history; login, register, profile, password reset/change |
| · Incident manager | [`uis/backoffice/incidents/`](./uis/backoffice/incidents/README.md) | Register, filter and move incidents through their lifecycle |
| · Incident CSV analysis | `uis/backoffice/incidents-analysis/` | Upload the incident CSV, see aggregates, export `results.csv` |
| Company API | [`services/api/`](./services/api/README.md) | One FastAPI app: `/auth`, `/users`, `/profiles`, `/suppliers`, `/inventory`, `/api/incidents` |
| Incident analyzer | [`scripts/analyze.py`](./scripts/analyze.py) | CLI used by the API to validate and aggregate the incident CSV |
| Shared validation | [`packages/shared/`](./packages/shared/README.md) | Privacy-safe incident CSV row validation |
| Data skill | [`skills/data-analysis/`](./skills/data-analysis/README.md) | pandas cleaning script with safety regressions |
| Docs and evidence | [`docs/`](./docs/README.md) | Architecture proposal, per-milestone checklists, test reports and screenshots |

Storage: users, profiles and suppliers in TinyDB (`services/api/data/`); inventory in PostgreSQL
(`DATABASE_URL`); incidents in SQLite by default (`INCIDENTS_DATABASE_URL` to override).

## Run with Docker (recommended)

```bash
docker compose up            # first run builds the images
```

Website http://localhost:3000 · backoffice http://localhost:3001/backoffice/ · API http://localhost:8000/docs.
Configuration comes from [`.env.example`](./.env.example) (versioned defaults, no secrets), overridden by an
optional git-ignored `.env`. Code is bind-mounted: edits reload without rebuilding. The backoffice reaches the API
through the Compose network as `http://api:8000`. Details: [`docs/evidence/ai-eng-container-project/`](./docs/evidence/ai-eng-container-project/README.md).

### Async tasks: Redis, Celery worker and Flower (DEV-55)

`docker compose up` also starts `redis` (broker and result store, `127.0.0.1:6379`, `noeviction`), `worker`
(Celery, a separate process from the API: same image, its own container) and `flower` (monitoring,
http://localhost:5555). With `REDIS_URL` set, `POST /api/incidents/analyze` answers `202 {"task_id"}` and the
worker analyses the file. `GET /tasks/{task_id}` returns `pending`, `started`, `retry`, `success` or `failure`.
Failed tasks go to the DLQ table `task_dead_letters`: a local PostgreSQL with
`infra/migrations/0007_task_dead_letters.sql`, passed as `DLQ_DATABASE_URL`, never Supabase.

```bash
DLQ_DATABASE_URL=postgresql+psycopg://user:pass@host.docker.internal:55432/nexova_local \
docker compose up -d redis worker flower api   # start (the worker logs "ready." when connected)
docker compose logs -f worker                  # one line per attempt: task_id, attempt, state, duration
docker compose stop worker                     # stop: warm shutdown, the running task finishes first;
                                               # queued messages stay in Redis until a worker starts again
```

Without Docker: `cd services/api && REDIS_URL=redis://localhost:6379/0 uv run celery -A app.celery_app worker -E --loglevel=INFO`;
stop it with Ctrl-C (warm shutdown). Without `REDIS_URL` the API keeps analysing synchronously (200), as in CI and
on the VPS. Details: [`docs/evidence/ai-eng-message-queue/`](./docs/evidence/ai-eng-message-queue/README.md).

### Production (VPS)

`docker-compose.prod.yml` is the lightweight production stack: `web` (nginx serving the static website on
`:3000` and the backoffice on `:3001`, which proxies API paths to `http://api:8000`) and `api` (uvicorn
without `--reload`, code baked into the image, unprivileged user). There are no bind mounts, each container
has a memory limit (`api` 256 MB, `web` 48 MB), data lives in the `api-data` volume, and the API refuses to
start without `JWT_SECRET_KEY`. Secrets come only from the server's `/opt/nexova/.env`
(template: [`deploy/env.production.example`](deploy/env.production.example)).

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

## Run it locally (without Docker)

Requirements: Python 3.11+ with [uv](https://docs.astral.sh/uv/), Node.js 20+.

```bash
# 1) API — http://127.0.0.1:8000/docs
cd services/api
cp .env.example .env          # set JWT_SECRET_KEY; DATABASE_URL only if you use inventory
uv sync --all-extras
uv run seed                   # demo suppliers (optional)
uv run uvicorn app.main:app --reload --port 8000

# 2) Backoffice — http://127.0.0.1:5500/backoffice/
cd uis/backoffice/inventory
npm ci && npm run build && npm run serve

# 3) Public website — any static server, e.g.
python3 -m http.server 8080 --directory uis/website
```

Backoffice routes: `/backoffice/login`, `/backoffice/` (suppliers), `/backoffice/inventory/products`,
`/backoffice/incidents/`, `/backoffice/incidents-analysis/`, `/backoffice/account/profile`.
Seed the incident manager with the historical CSV: `cd services/api && uv run python ../../scripts/seed_incidents.py`.

## Tests

```bash
cd services/api && uv run pytest -q                              # API (live Supabase/Resend tests skip unless enabled in .env)
python3 -m unittest discover -s scripts/tests                     # incident analyzer
cd uis/backoffice/inventory && npm run typecheck && npm run lint && npm test
cd uis/backoffice/suppliers && npm ci && npm test
cd uis/backoffice/incidents && npm ci && npm test
node uis/backoffice/incidents-analysis/tests/dashboard.test.js
cd uis/backoffice/inventory && npm run e2e                        # full E2E: Docker + Google Chrome
```

CI: [`.github/workflows/eh01-tests.yml`](./.github/workflows/eh01-tests.yml). Integration evidence for the
merged `main`: [`docs/evidence/main-integration/`](./docs/evidence/main-integration/REPORT.md).

## Folder conventions

`uis/` frontends · `services/` the single company API · `data/` raw → pipelines → process → eval ·
`agents/`, `skills/`, `mcps/` AI · `workflows/` automation · `packages/`, `shared/` reuse ·
`infra/`, `scripts/`, `internal/` operations · `docs/` cross-cutting docs. Each folder has its own README.

Built on the 4Geeks Academy AI Engineering company-project template.
