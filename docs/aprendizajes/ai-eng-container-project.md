# Company Monorepo Containerization
- **Qué pedía el reto:** que cualquiera levante el monorepo con `docker compose up`: un contenedor para las dos
  interfaces (3000/3001), otro para la API FastAPI con `--reload`, red con nombre, configuración por `.env`,
  sin secretos en Git y desplegado en el VPS.
- **Qué se hizo y decisiones clave:**
  - `services/Dockerfile` (python:3.12-slim + `uv pip install -r requirements.txt`, exportado de `uv.lock`) y
    `services/docker-entrypoint.sh` (secreto JWT aleatorio por arranque si `.env` no trae uno).
  - `uis/Dockerfile` (node:22-alpine, `npm ci` por app) + `uis/start.sh` (web :3000, backoffice :3001, `tsc --watch`).
  - `docker-compose.yml`: red `nexova-net`, bind mounts, volúmenes anónimos para `node_modules`, healthcheck de la API.
  - `serve.cjs` hace de proxy de las rutas de la API hacia `http://api:8000`: el navegador habla con su mismo
    origen y el tráfico entre contenedores usa el nombre del servicio.
  - `.env.example` (versionado, sin secretos) + `.env` opcional: Compose carga ambos en ese orden.
- **Conceptos clave:**
  - *DNS de Compose:* dentro de `nexova-net`, `api` resuelve al contenedor de la API; `localhost` es el propio contenedor.
  - *Bind mount + volumen anónimo:* `./uis:/repo/uis` monta el código, y `/repo/uis/.../node_modules` evita que el
    montaje tape las dependencias instaladas en la imagen.
  - *`env_file` con `required: false`:* permite que un clon sin `.env` arranque igualmente.
  - *Polling:* en macOS (colima/Docker Desktop) los cambios del host no siempre generan eventos inotify dentro del
    contenedor; `WATCHFILES_FORCE_POLLING=true` y `tsc --watchFile dynamicPriorityPolling`.
- **Comandos que conviene recordar:** `docker compose up -d --build` · `docker compose ps` · `docker compose logs api`
  · `docker compose exec uis wget -qO- http://api:8000/health` · `docker network inspect nexova-net` ·
  `uv export --no-dev --no-hashes -o requirements.txt`
- **Errores que aparecieron y cómo se resolvieron:**
  - `tsc --watch` y `uvicorn --reload` no veían cambios → polling.
  - En un clon dentro de `/private/tmp` la API decía `No module named 'app'`: colima solo comparte `$HOME`, el bind
    mount llegaba vacío. Con el clon en `$HOME` funciona.
  - El contenedor habría escrito en la TinyDB de desarrollo del host → datos propios en `data/compose/`.
- **Dónde aplicarlo en el futuro:** cualquier proyecto con frontend + API: proxy en el servidor del frontend para
  usar nombres de servicio, valores por defecto versionados sin secretos y secretos solo en `.env`.
- **Criterios oficiales y evidencia:** ver la tabla de [`docs/evidence/ai-eng-container-project/README.md`](../evidence/ai-eng-container-project/README.md)
  (6 ✅, Next.js pendiente de decisión, VPS bloqueado).
