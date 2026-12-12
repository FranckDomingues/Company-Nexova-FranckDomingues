# Integration of the 12 open PRs into `main` — 2026-12-12

All milestone PRs were merged with **merge commits** (history preserved). Before each merge the branch was
tested locally; PRs that conflicted with the already-integrated `main` got a `Merge main into …` commit on
their own branch with the resolution, then were merged.

| Order | PR | Branch | Conflicts | Resolution |
|---|---|---|---|---|
| 1 | #1 | agent-memory-bank | — | docs only |
| 2 | #2 | backend-architecture-proposal | — | docs only |
| 3 | #4 | supplier-directory | — | — |
| 4 | #5 | auth-api (AUTH-01) | — | retargeted to `main` |
| 5 | #9 | inventory-orm-dual-db | — | retargeted to `main` |
| 6 | #10 | inventory-backoffice (Hito 5) | — | retargeted to `main` |
| 7 | #11 | auth-frontend (AUTH-02) | — | — |
| 8 | #12 | password-reset (AUTH-03) | — | — |
| 9 | #8 | bullet-proof-applications | suppliers page, auth bundle | AUTH-02 guard kept; tested `NexovaSupplierUtils` adopted; tests aligned with AUTH-02 and bcrypt-sha256 |
| 10 | #3 | incidents-analysis (+ backend-foundation) | API skeleton, backoffice root | incidents router registered in the shared API; dashboard moved off the backoffice root |
| 11 | #6 | centralized-incident-manager | second FastAPI app | `app/incidents/` package, error contract scoped to its routes, own store (`INCIDENTS_DATABASE_URL`) |
| 12 | #7 | error-handling-audit (EH-01) | analyzer, API errors, CI | EH-01 code kept; sanitized errors scoped to the analysis router; CI installs from `uv.lock` |

## Verification on the merged `main`

| Check | Command | Result |
|---|---|---|
| API | `cd services/api && uv run pytest -q` | 125 passed, 6 skipped (live Supabase/Resend opt-in) |
| Incident analyzer | `python3 -m unittest discover -s scripts/tests` | 14 OK |
| Shared validation | `pytest packages/shared/tests` | 1 passed |
| Data skill | `unittest discover -s skills/data-analysis/tests` (pandas) | 9 OK |
| Inventory UI | `npm run typecheck && npm run lint && npm test` | 142 passed, 14 skipped |
| Suppliers UI | `npm test` | 11 passed |
| Incident manager UI | `npm test` | all DOM scenarios passed |
| Incident analysis UI | `node …/incidents-analysis/tests/dashboard.test.js` | 5 scenarios passed |
| End-to-end | `npm run e2e` (Docker Postgres 16 + API + headless Chrome, simulated email provider) | **56 passed, 0 failed** |
| Startup | API `/health`, `/docs`, `/api/incidents/summary` → 200; backoffice `/`, `/login`, inventory, incidents, incidents-analysis, profile → 200 | OK |
| Clean clone | README steps from a fresh clone (API + seed + backoffice) | OK |
| CI | `eh01-tests.yml` on PR #7 | pass |

Screenshots: [incident manager](01-incident-manager.png) (seeded with the historical CSV: 96 valid,
4 invalid), [incident CSV analysis](02-incidents-analysis.png),
[supplier directory as manager, from the E2E run](03-supplier-directory-e2e.png).

## Known limitation

`services/api/.env` on the development machine enables the 5 live inventory PostgreSQL tests, but the
Supabase pooler answers `tenant/user … not found` (project paused or deleted). They are opt-in and skip in
a clean clone and in CI; the E2E run covers inventory against a disposable PostgreSQL 16 container instead.
