# Evidencia — Colas de mensajes y tareas asíncronas (DEV-55)

Todo corrió en local con `docker compose` (desarrollo):
- `redis:7.4-alpine`;
- la API;
- el `worker` de Celery, como uid 65534;
- `mher/flower:2.0.1`;
- la DLQ en el PostgreSQL local (contenedor `nexova-pg-telemetry`, base `nexova_local`).

No se tocó `docker-compose.prod.yml`, el VPS ni Supabase.

## Endpoint elegido

`POST /api/incidents/analyze`: el análisis de un CSV de incidencias de hasta 100 MB, más la notificación por webhook. Es la operación síncrona más pesada de la API:
- tarda 850 ms con un CSV de 37 MB (300.000 filas), sin contar el webhook;
- crece con el tamaño del archivo, hasta el límite de 100 MB;
- bloqueaba la respuesta hasta terminar.

Las demás rutas:
- son CRUD o lecturas acotadas;
- `GET /telemetry/report` ya tiene caché de 60 s;
- `POST /reporting/pipeline-runs` ya respondía 202.

## Archivos

| Archivo | Qué demuestra |
|---|---|
| `live-run.txt` | Ejecución real de los 6 escenarios con `GET /tasks/{id}` consultado cada 50 ms: 1) 202 y su latencia por tamaño; 2) ciclo de vida; 3) reintentos con backoff de 5 s y 10 s y éxito al 3.er intento; 4) DLQ tras 4 intentos (5, 10 y 20 s de espera); 5) CSV inválido directo a la DLQ, sin reintentos; 6) worker parado → 3 mensajes en Redis; API parada → el worker los procesa todos; contenido de un mensaje: 124 bytes con solo `upload_id`. |
| `latency.txt` | `curl` del 202 asíncrono frente al endpoint síncrono anterior: 13 KB, 3,7 MB y 37 MB. |
| `dlq-table.txt` | Filas de `task_dead_letters`: `task_id`, intento, `max_retries`, motivo, error completo, argumentos (solo `upload_id`) y `failed_at`. |
| `migration-0007-local.txt` | `0007_task_dead_letters.sql` aplicada dos veces en el PostgreSQL local (idempotente): estructura, `UNIQUE (task_id)`, CHECK y RLS. |
| `worker-start-stop.txt` | El worker arranca y se conecta a Redis, en Compose y sin Docker. Para con apagado en caliente (`docker compose stop worker` y Ctrl-C). |
| `backoffice-proxy.txt` | Las dos llamadas del dashboard a través del proxy del backoffice (`:3001`): 202 y luego `GET /tasks/{id}` → `success`. |
| `flower-tasks.png` | Flower → Tasks: tareas `SUCCESS` y una `FAILURE` (CSV inválido, en la DLQ); los `kwargs` solo llevan `upload_id`. |
| `flower-dlq-task.png` | Flower → detalle de la tarea de la DLQ: `FAILURE`, `Retries 3` y el traceback. |
| `flower-workers.png` | Flower → Workers: 23 completadas, 2 fallidas y 5 reintentos en total. |
| `mutation.txt` | 6 mutaciones (reintento inmediato, `max_retries=2`, sin escritura en la DLQ, ACK antes de ejecutar, CSV dentro del mensaje, reintentar un CSV inválido): los tests detectan todas. |

## Medidas

| Medida | Valor |
|---|---|
| 202 con 13 KB | 4–22 ms (asíncrono) frente a 2–5 ms (síncrono; el análisis de 100 filas es instantáneo) |
| 202 con 3,7 MB | 27–30 ms frente a 82–90 ms |
| 202 con 37 MB | 127–153 ms frente a 835–851 ms. El tiempo restante del 202 es la subida del archivo, no la tarea. |
| 202 mientras la tarea tarda 15 s (reintentos) | 4 ms (`live-run.txt`, escenario 3) |
| Primer POST tras arrancar la API | 307 ms → 33 ms, después de precalentar la conexión del productor en el arranque |

## Decisiones

- **Mensajes ligeros:** la API guarda el CSV en `services/api/data/uploads/`, un directorio compartido por el bind mount, y encola solo `{"upload_id": "<32 hex>"}`. Un id mal formado no puede salir de ese directorio.
- **ACK tras el éxito y timeout:**
  - `task_acks_late`, `task_reject_on_worker_lost` y `worker_prefetch_multiplier=1`;
  - `soft_time_limit` de 120 s y `time_limit` de 150 s;
  - `visibility_timeout` de Redis de 3.600 s.
- **Reintentos:**
  - solo los errores transitorios (E/S, conexión, timeout);
  - `countdown = 5 · 2^n` (5, 10 y 20 s);
  - `max_retries=3`, es decir, 4 intentos.
- **DLQ:**
  - tras agotar los reintentos (`max_retries_exceeded`) o ante un error permanente (`non_retryable`: CSV inválido, upload ausente, timeout);
  - una fila por `task_id`, sin duplicados si se reentrega el mensaje;
  - el CSV se conserva para reprocesarlo.
- **Estados de `GET /tasks/{id}`:** los de Celery en minúsculas. Además de `pending`, `started`, `success` y `failure`, aparece `retry` mientras espera el siguiente intento. Un id desconocido da `pending`, porque Celery no los distingue.
- **Sin Redis** (CI, VPS actual): la API sigue respondiendo 200 de forma síncrona y `GET /tasks` devuelve 503.
- **Resultados para exportar:** `GET /api/incidents/results/export` lee de Redis cuando hay cola, porque el análisis ocurre en otro proceso.
- **Dashboard del backoffice:** ante un 202, consulta `GET /tasks/{id}` cada 500 ms y muestra «en cola», «analizando» y «reintentando». El proxy del backoffice ahora reenvía `/tasks`.

Tests:
- `services/api/tests/test_message_queue.py`: 12, en CI y sin Redis (Celery eager y DLQ en SQLite);
- la suite de la API sin los tests en vivo;
- `uis/backoffice/incidents-analysis/tests/dashboard.test.js`: 8 escenarios.
