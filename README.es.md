# Nexova Solutions — monorepo de la empresa

Monorepo de **Nexova Solutions** (consultora de RR. HH. y selección de talento; Chile + Argentina), construido a lo
largo de los hitos de AI Engineering de 4Geeks Academy. El briefing de la empresa está en
[`CONTEXT.es.md`](./CONTEXT.es.md) ([English](./CONTEXT.md)).

_English version: [README.md](./README.md)._

## Qué hay aquí

| Área | Ruta | Qué hace |
|---|---|---|
| Web pública | [`uis/website/`](./uis/website/README.md) | Sitio corporativo estático + formulario de interés accesible (Hito 1) |
| Backoffice | [`uis/backoffice/`](./uis/backoffice/README.md) | Herramientas internas con un único login (`NexovaAuth`, JWT) |
| · Directorio de proveedores | `uis/backoffice/index.html`, `suppliers/` | Alta de proveedores, tarifas y estado (manager/admin) |
| · Inventario | [`uis/backoffice/inventory/`](./uis/backoffice/inventory/README.md) | Activos, entradas/salidas, historial; login, registro, perfil, recuperación y cambio de contraseña |
| · Gestor de incidencias | [`uis/backoffice/incidents/`](./uis/backoffice/incidents/README.md) | Registrar, filtrar y avanzar incidencias en su ciclo de vida |
| · Análisis CSV de incidencias | `uis/backoffice/incidents-analysis/` | Subir el CSV, ver agregados y exportar `results.csv` |
| API de la empresa | [`services/api/`](./services/api/README.md) | Una sola app FastAPI: `/auth`, `/users`, `/profiles`, `/suppliers`, `/inventory`, `/api/incidents` |
| Analizador de incidencias | [`scripts/analyze.py`](./scripts/analyze.py) | CLI que usa la API para validar y agregar el CSV |
| Validación compartida | [`packages/shared/`](./packages/shared/README.md) | Validación de filas del CSV sin exponer datos personales |
| Skill de datos | [`skills/data-analysis/`](./skills/data-analysis/README.md) | Script de limpieza con pandas y regresiones de seguridad |
| Docs y evidencias | [`docs/`](./docs/README.md) | Propuesta de arquitectura, checklists por hito, informes de tests y capturas |

Almacenamiento: usuarios, perfiles y proveedores en TinyDB (`services/api/data/`); inventario en PostgreSQL
(`DATABASE_URL`); incidencias en SQLite por defecto (`INCIDENTS_DATABASE_URL` para cambiarlo).

## Arrancar con Docker (recomendado)

```bash
docker compose up            # la primera vez construye las imágenes
```

Web http://localhost:3000 · backoffice http://localhost:3001/backoffice/ · API http://localhost:8000/docs.
La configuración sale de [`.env.example`](./.env.example) (valores por defecto versionados, sin secretos) y la
sobrescribe un `.env` opcional ignorado por Git. El código va montado: los cambios se recargan sin reconstruir. El
backoffice llega a la API por la red de Compose como `http://api:8000`. Detalles:
[`docs/evidence/ai-eng-container-project/`](./docs/evidence/ai-eng-container-project/README.md).

### Tareas asíncronas: Redis, worker de Celery y Flower (DEV-55)

`docker compose up` también arranca:
- `redis`: broker y almacén de resultados, en `127.0.0.1:6379`, con `noeviction`;
- `worker`: Celery, en un proceso aparte de la API, con la misma imagen y su propio contenedor;
- `flower`: monitorización en http://localhost:5555.

Con `REDIS_URL`, `POST /api/incidents/analyze` responde `202 {"task_id"}` y el worker analiza el archivo. `GET /tasks/{task_id}` devuelve `pending`, `started`, `retry`, `success` o `failure`. Las tareas fallidas van a la tabla DLQ `task_dead_letters`. Esa tabla está en un PostgreSQL local con `infra/migrations/0007_task_dead_letters.sql`, se pasa en `DLQ_DATABASE_URL` y nunca va a Supabase.

```bash
DLQ_DATABASE_URL=postgresql+psycopg://usuario:clave@host.docker.internal:55432/nexova_local \
docker compose up -d redis worker flower api   # arrancar (el worker escribe "ready." al conectarse)
docker compose logs -f worker                  # una línea por intento: task_id, intento, estado, duración
docker compose stop worker                     # parar: apagado en caliente, termina la tarea en curso;
                                               # los mensajes en cola esperan en Redis a otro worker
```

Sin Docker:
- arrancar: `cd services/api && REDIS_URL=redis://localhost:6379/0 uv run celery -A app.celery_app worker -E --loglevel=INFO`;
- parar: Ctrl-C (apagado en caliente).

Sin `REDIS_URL`, la API sigue analizando de forma síncrona (200), como en la CI y en el VPS. Detalles en [`docs/evidence/ai-eng-message-queue/`](./docs/evidence/ai-eng-message-queue/README.md).

### Producción (VPS)

`docker-compose.prod.yml` es el stack ligero de producción: `web` (nginx sirve la web estática en `:3000`
y el backoffice en `:3001`, que redirige las rutas de la API a `http://api:8000`) y `api` (uvicorn sin
`--reload`, código dentro de la imagen, usuario sin privilegios). No hay bind mounts. Cada contenedor tiene
un límite de memoria (`api` 256 MB, `web` 48 MB), los datos viven en el volumen `api-data` y la API no
arranca sin `JWT_SECRET_KEY`. Los secretos vienen solo de `/opt/nexova/.env` en el servidor
(plantilla: [`deploy/env.production.example`](deploy/env.production.example)).

```bash
docker compose -f docker-compose.prod.yml up -d --build
```

## Cómo arrancarlo en local (sin Docker)

Requisitos: Python 3.11+ con [uv](https://docs.astral.sh/uv/), Node.js 20+.

```bash
# 1) API — http://127.0.0.1:8000/docs
cd services/api
cp .env.example .env          # define JWT_SECRET_KEY; DATABASE_URL solo si usas inventario
uv sync --all-extras
uv run seed                   # proveedores de ejemplo (opcional)
uv run uvicorn app.main:app --reload --port 8000

# 2) Backoffice — http://127.0.0.1:5500/backoffice/
cd uis/backoffice/inventory
npm ci && npm run build && npm run serve

# 3) Web pública — cualquier servidor estático, p. ej.
python3 -m http.server 8080 --directory uis/website
```

Rutas del backoffice: `/backoffice/login`, `/backoffice/` (proveedores), `/backoffice/inventory/products`,
`/backoffice/incidents/`, `/backoffice/incidents-analysis/`, `/backoffice/account/profile`.
Cargar el histórico en el gestor de incidencias: `cd services/api && uv run python ../../scripts/seed_incidents.py`.

## Tests

```bash
cd services/api && uv run pytest -q                              # API (los tests en vivo de Supabase/Resend se saltan salvo que se activen en .env)
python3 -m unittest discover -s scripts/tests                     # analizador de incidencias
cd uis/backoffice/inventory && npm run typecheck && npm run lint && npm test
cd uis/backoffice/suppliers && npm ci && npm test
cd uis/backoffice/incidents && npm ci && npm test
node uis/backoffice/incidents-analysis/tests/dashboard.test.js
cd uis/backoffice/inventory && npm run e2e                        # E2E completo: Docker + Google Chrome
```

CI: [`.github/workflows/eh01-tests.yml`](./.github/workflows/eh01-tests.yml). Evidencias de la integración de
`main`: [`docs/evidence/main-integration/`](./docs/evidence/main-integration/REPORT.md).

## Convenciones de carpetas

`uis/` frontends · `services/` la API única de la empresa · `data/` raw → pipelines → process → eval ·
`agents/`, `skills/`, `mcps/` IA · `workflows/` automatización · `packages/`, `shared/` reutilización ·
`infra/`, `scripts/`, `internal/` operaciones · `docs/` documentación transversal. Cada carpeta tiene su README.

Basado en la plantilla de proyecto de empresa de AI Engineering de 4Geeks Academy.
