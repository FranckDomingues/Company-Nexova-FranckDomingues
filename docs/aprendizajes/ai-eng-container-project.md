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
  - Next.js: las dos interfaces se sirven tal cual (HTML + TypeScript), sin reescribirlas (decisión de Francisco;
    se pregunta a Alex si lo acepta).
  - Producción: `docker-compose.prod.yml` + `deploy/`. nginx sirve los estáticos en 3000/3001 y hace de proxy a
    `api:8000`; la API usa uvicorn sin `--reload`, código dentro de la imagen y usuario sin privilegios. Hay
    límites de memoria por contenedor porque el VPS tiene 957 MB compartidos con OpenClaw. Los secretos solo
    están en `/opt/nexova/.env`.
- **Conceptos clave:**
  - *Desarrollo frente a producción:* en desarrollo se usan bind mounts y recarga en caliente; en producción, una
    imagen inmutable sin recarga, `restart: unless-stopped` y `mem_limit`, y un arranque que falla si falta un secreto.
  - *DNS de Compose:* dentro de `nexova-net`, `api` resuelve al contenedor de la API; `localhost` es el propio contenedor.
  - *Bind mount + volumen anónimo:* `./uis:/repo/uis` monta el código, y `/repo/uis/.../node_modules` evita que el
    montaje tape las dependencias instaladas en la imagen.
  - *`env_file` con `required: false`:* permite que un clon sin `.env` arranque igualmente.
  - *Polling:* en macOS (colima/Docker Desktop) los cambios del host no siempre generan eventos inotify dentro del
    contenedor; `WATCHFILES_FORCE_POLLING=true` y `tsc --watchFile dynamicPriorityPolling`.
- **Comandos que conviene recordar:** `docker compose up -d --build` · `docker compose ps` · `docker compose logs api`
  · `docker compose exec uis wget -qO- http://api:8000/health` · `docker network inspect nexova-net` ·
  `uv export --no-dev --no-hashes -o requirements.txt` · `docker compose -f docker-compose.prod.yml up -d` ·
  `docker stats --no-stream`
- **Errores que aparecieron y cómo se resolvieron:**
  - `tsc --watch` y `uvicorn --reload` no veían cambios → polling.
  - En un clon dentro de `/private/tmp` la API decía `No module named 'app'`: colima solo comparte `$HOME`, el bind
    mount llegaba vacío. Con el clon en `$HOME` funciona.
  - El contenedor habría escrito en la TinyDB de desarrollo del host → datos propios en `data/compose/`.
  - Las páginas de incidencias llamaban a `http://127.0.0.1:8000` fijo, que en producción apunta al equipo del
    visitante → ahora leen `NEXOVA_API_URL` de `/backoffice/config.js` (mismo origen detrás del proxy).
  - El builder clásico de Docker (sin BuildKit) no compila en amd64 desde un Mac ARM cuando hay un paso `RUN`, y
    `docker load` rechazó una imagen con capas mezcladas. Solución: la imagen de nginx no tiene `RUN` y se
    construye en el propio VPS; la de la API se compila en amd64 y se envía con `docker save | ssh docker load`.
  - `needrestart` de Ubuntu podría reiniciar servicios (OpenClaw) al instalar paquetes → `NEEDRESTART_SUSPEND=1`.
- **Dónde aplicarlo en el futuro:** cualquier proyecto con frontend + API: proxy en el servidor del frontend para
  usar nombres de servicio, valores por defecto versionados sin secretos y secretos solo en `.env`.
- **Criterios oficiales y evidencia:** ver la tabla de [`docs/evidence/ai-eng-container-project/README.md`](../evidence/ai-eng-container-project/README.md)
  (8 ✅; Next.js como excepción documentada, pendiente de la respuesta de Alex). Producción en http://147.182.180.147:3000 / :3001 / :8000/docs.
