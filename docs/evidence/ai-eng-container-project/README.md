# Company Monorepo Containerization — evidence

Stack: `api` (FastAPI, `services/Dockerfile`) + `uis` (website :3000 and backoffice :3001 in one container,
`uis/Dockerfile` + `uis/start.sh`), both on the named network `nexova-net` (`docker-compose.yml`).

| Criterion | Status | Evidence |
|---|---|---|
| `docker compose up` from the root starts everything with no extra setup | ✅ | Fresh clone **without `.env`**: `api` healthy, `uis` up; `:3000` 200, `:3001/backoffice/` 200, `:8000/docs` 200. Defaults come from `.env.example`; the API generates a per-run JWT secret when none is configured |
| Host code changes visible without rebuilding (both services) | ✅ | Temporary edits (reverted): `uis/website/index.html` served at once; `src/terms.ts` recompiled by `tsc --watch` into `dist/`; `app/main.py` reloaded by `uvicorn --reload` (`/health` changed and came back). Polling watchers (`WATCHFILES_FORCE_POLLING`, tsc `dynamicPriorityPolling`) because the Docker VM on macOS does not forward inotify events |
| Interfaces container runs both **Next.js** apps on 3000 and 3001 | ✅ with decision | One container serves both apps on 3000/3001 ([01](01-website-3000.png), [02](02-backoffice-3001-login.png)). They are **not Next.js** (static HTML + TypeScript from earlier milestones). **Decision (Francisco, 2026-12-12):** serve them as they are rather than rewrite both frontends; **documented exception, pending the tech lead's (Alex) answer** |
| Services talk by Docker service name, not `localhost` | ✅ | `uis` proxies `/auth`, `/users`, `/suppliers`, `/inventory`, `/api`… to `API_INTERNAL_URL=http://api:8000`. From `uis`: `wget http://api:8000/health` → ok, `localhost:8000` → refused ([compose-ps.txt](compose-ps.txt)). Register → login → `/auth/me` through `:3001` succeeded |
| No secrets in any Dockerfile or `docker-compose.yml` | ✅ | grep for secret/password/key/token values: none. `.env.example` holds only empty or non-secret defaults |
| `.env` git-ignored and never committed | ✅ | `git check-ignore -v .env` → `.gitignore:12`; `git log --all -- .env '**/.env'` → 0 commits |
| `.dockerignore` in `/uis/` and `/services/` | ✅ | `uis/.dockerignore` (node_modules, .next, .env*, *.log…), `services/.dockerignore` (__pycache__, *.pyc, .env*, tests/, *.log…) |
| Deployed and running in production on the existing VPS | ✅ | `docker compose -f docker-compose.prod.yml up -d` on 147.182.180.147 (2026-12-13 01:31 UTC), secrets only in `/opt/nexova/.env` (600). Checked from outside: `:3000/` 200, `:3001/backoffice/*` 200, `:3001/health` 200 (nginx → `api:8000`), `:8000/docs` 200; register → login → CSV analyzer through `:3001` OK. Memory: api ~60–95 MB / 256 MB, web ~3–5 MB / 48 MB. OpenClaw gateway kept PID 996248 (no restart), firewall untouched. [prod-compose-ps.txt](prod-compose-ps.txt), [03](03-prod-website-3000.png), [04](04-prod-backoffice-3001-login.png), [05](05-prod-api-docs-8000.png) |

Notes
- `services/requirements.txt` is exported from `services/api/uv.lock` (`uv export --no-dev --no-hashes`), so the image installs
  exactly the tested versions with `uv pip install -r requirements.txt`.
- Compose keeps its own data in `services/api/data/compose/` (git-ignored), separate from host development data.
- The incident pages (`/backoffice/incidents*`) load `/backoffice/config.js`, so behind the Compose/nginx proxy they call the API on the same origin; without it they keep their previous defaults (`127.0.0.1:8000`, Codespaces).
