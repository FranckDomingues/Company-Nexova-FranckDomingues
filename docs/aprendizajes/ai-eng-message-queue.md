# Colas de mensajes y tareas asíncronas (DEV-55)

- **Qué pedía el reto:** sacar de la petición HTTP la operación más pesada de la API.
  - El endpoint encola la tarea en Redis con Celery y responde `202 {"task_id"}` al momento.
  - Un worker aparte la procesa y `GET /tasks/{task_id}` devuelve su estado.
  - Además: reintentos con backoff exponencial, una DLQ en base de datos tras 3 reintentos y Flower para verla.
- **Qué se hizo y decisiones clave:**
  - **Operación elegida:** `POST /api/incidents/analyze`. Tarda 850 ms con 37 MB, más el webhook, y crece hasta el límite de 100 MB.
  - **`services/api/app/celery_app.py`:**
    - Redis como broker y como backend de resultados (`REDIS_URL`);
    - `acks_late`, `reject_on_worker_lost` y `prefetch=1`;
    - límites de 120/150 s;
    - eventos para Flower.
  - **`app/tasks/incident_analysis.py`:**
    - la tarea `nexova.analyze_incident_upload(upload_id)`;
    - clasifica los errores en transitorios (reintento con `5·2^n` s) y permanentes (DLQ directa);
    - registra cada intento en el log.
  - **`app/incident_analysis.py`:** el análisis, sin FastAPI, compartido por el worker y el camino síncrono.
  - **`app/dead_letters.py` + `infra/migrations/0007_task_dead_letters.sql`:** la DLQ en el PostgreSQL local (`DLQ_DATABASE_URL`). Rechaza un host de Supabase.
  - **`app/routes/tasks.py`:** `GET /tasks/{task_id}` con los estados de Celery en minúsculas.
  - **`docker-compose.yml`** (solo desarrollo): `redis` (`noeviction`, AOF), `worker` (la misma imagen, como `nobody`) y `flower` (`:5555`).
  - **Sin `REDIS_URL`**, la API sigue síncrona, así que la CI y el VPS no cambian.
  - **El dashboard del backoffice** sigue la tarea con `GET /tasks/{id}`, y el proxy reenvía `/tasks`.
- **Conceptos clave:**
  - *Productor/consumidor:* la API solo guarda el archivo y encola. Con el worker parado y la API también parada, los 3 mensajes esperaron en Redis (`LLEN nexova = 3`) y se procesaron al volver el worker (`live-run.txt`, escenario 6).
  - *Mensajes ligeros:* el mensaje de un CSV de 13 KB ocupa 124 bytes y contiene solo `{"upload_id": "…"}`. El archivo está en un directorio compartido.
  - *ACK tras el éxito:* con `task_acks_late`, si el worker muere a mitad de una tarea el mensaje vuelve a la cola. Por eso la DLQ es idempotente por `task_id`.
  - *Backoff:* las esperas son de 5, 10 y 20 s, y en Flower se ve `Retries 3` en la tarea que acabó en la DLQ.
  - *No todo error merece reintento:* un CSV con cabeceras inválidas falla igual 4 veces, así que va a la DLQ en el intento 1 (`non_retryable`).
  - *Estados de Celery:* `PENDING` también significa «id desconocido». `STARTED` solo existe con `task_track_started`, y `RETRY` aparece entre intentos.
- **Comandos que conviene recordar:**
  - `DLQ_DATABASE_URL=… docker compose up -d redis worker flower api`
  - `docker compose logs -f worker` · `docker compose stop worker` (apagado en caliente)
  - `docker compose exec redis redis-cli LLEN nexova` (mensajes en cola)
  - `cd services/api && REDIS_URL=redis://localhost:6379/0 uv run celery -A app.celery_app worker -E --loglevel=INFO`
  - `INCIDENT_TASK_FAIL_ATTEMPTS=2 docker compose up -d worker` (hook de demo: fallan los N primeros intentos)
  - `uv run pytest -q tests/test_message_queue.py` (en `services/api`)
- **Errores que aparecieron y cómo se resolvieron:**
  - **El primer POST tras arrancar tardaba 307 ms**, por la conexión del productor, que se abre al primer uso. Ahora se precalienta en el `lifespan` de la API: 33 ms en el primer POST y unos 4 ms después.
  - **Celery avisaba de que el worker corría como root.** Ahora corre con `user: "65534:65534"`.
  - **El build de la imagen falló** al descargar la imagen base dos veces en paralelo. Se resolvió con `docker pull python:3.12-slim` y construyendo por separado.
  - **El resultado para exportar vivía en la memoria del proceso de la API**, y el worker es otro proceso. Ahora se guarda en Redis cuando hay cola.
  - En zsh, una variable llamada `path` sobrescribe `PATH`: el bucle de medición se quedó sin `curl` hasta renombrarla.
- **Dónde aplicarlo en el futuro:** cualquier operación lenta o que dependa de terceros puede seguir el mismo esquema:
  - informes, envíos masivos de correo o reindexado de documentos para RAG;
  - id en el mensaje, ACK tardío, timeout, reintentos solo de errores transitorios y DLQ consultable.
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| Redis en Docker y los workers conectados sin errores | `worker-start-stop.txt` (`Connected to redis://…`, `ready.`); `docker-compose.yml` |
| 202 con `task_id` en < 200 ms, sin depender de la tarea | `latency.txt` (4–153 ms hasta 37 MB); `live-run.txt` 3 (4 ms con una tarea de 15 s) |
| `GET /tasks/{id}` con el estado correcto en cada fase | `live-run.txt` 2–5 (`pending → started → retry → success/failure`); tests |
| Reintentos con backoff, nunca inmediatos | `live-run.txt` 3–4 (`Retry in 5s / 10s / 20s`); `mutation.txt` |
| Tras los fallos, la tarea en la DLQ con `task_id`, intento y error | `dlq-table.txt`; `live-run.txt` 4 |
| Worker separado: parar la API no lo detiene ni pierde mensajes | `live-run.txt` 6 |
| Los mensajes solo llevan identificadores | `live-run.txt` 6 (124 bytes); `flower-tasks.png` (kwargs); test |
| Flower con al menos una tarea completada y una fallida | `flower-tasks.png`, `flower-dlq-task.png`, `flower-workers.png` |
