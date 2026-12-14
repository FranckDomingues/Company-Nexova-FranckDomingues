# Evidencia — Procesos en segundo plano: script nocturno de telemetría (DEV-53)

Primero todo corrió contra el **PostgreSQL local** (Docker, base `nexova_pipeline`) con el pipeline real del Hito 6, lanzado como subproceso con el intérprete de su entorno (`PIPELINE_PYTHON`). Después, con las decisiones de Francisco (2026-12-13), se instaló en el **crontab del VPS** con el pipeline en modo `--no-prefect`, y `0006` se aplicó **solo en Supabase Nexova-test**.

| Archivo | Qué demuestra |
|---|---|
| `migration-local.txt` | `0006_job_runs.sql` aplicada dos veces con `psql -1`: exit 0 e idempotente. Estructura: `target_date`, CHECK de estados, índice `(job_name, target_date)`, índice único parcial `WHERE status = 'processing'` (el lock) y RLS. |
| `runs.txt` | Logs reales de cada escenario: |
| | 1) éxito; |
| | 2) mismo día otra vez → `skipped_duplicate` (sin CSV ni pipeline); |
| | 3) **dos instancias en el mismo milisegundo**: una gana el lock, la otra queda cancelada; |
| | 4) segunda instancia 2 s después → `skipped_locked`; |
| | 5) el pipeline falla → `failed` con su error; |
| | 6) SIGTERM a mitad → `failed` (antes y después de reenviar SIGTERM al pipeline); |
| | 7) fila zombi de un SIGKILL → cerrada como `abandoned`; reintento del día fallido → `completed` reutilizando el CSV; |
| | 8) la **línea del crontab** con el entorno mínimo de cron (`env -i`), sin `TARGET_DATE` → ayer en UTC. |
| `job-runs-and-pipeline-runs.txt` | `job_runs` de todas las ejecuciones (0 filas en `processing`) y las filas de `reporting.pipeline_runs` que escribió cada subproceso del pipeline: dos capas, dos tablas. |
| `supabase-0006.txt` | `0006` aplicada dos veces en Nexova-test (comprobando antes la ref del proyecto): tabla, RLS, CHECK, índices; anon/authenticated sin `SELECT`; `telemetry_events` intacta (24 filas). |
| `local-no-prefect.txt` | Modo `--no-prefect` en local con un entorno sin Prefect (`requirements-cron.txt`): éxito, y el paso opcional que falla queda `FAILED` sin tumbar la corrida, igual que con Prefect. |
| `vps-install.txt` | Instalación en el VPS (solo archivos bajo `/opt/nexova`, sin apt), **ejecución de prueba con la línea del crontab** (`env -i`), **memoria medida** cada 0,5 s, duplicado → `skipped_duplicate`, `crontab -l` y las filas de `job_runs` / `pipeline_runs` en Nexova-test. OpenClaw con el mismo PID. |
| `csv-sample.txt` | `data/raw/telemetry_2026-12-13.csv`: cabecera y primeras filas; 32 filas = las de `telemetry_events` de ese día UTC. |

Tests: `services/api/tests/test_nightly_export.py` (12, en CI, con SQLite) y la suite de la API completa (245 passed sin los tests en vivo).

## Memoria en el VPS (ejecución de prueba, 2026-12-14 03:14 UTC)

| Medida | Valor |
|---|---|
| Duración | 5,5 s |
| RSS máximo del proceso más grande (`/usr/bin/time -v`) | 107 MB |
| RSS máximo sumando el job y el pipeline (muestreo cada 0,5 s) | 162 MB |
| Memoria disponible: antes → mínimo durante la ejecución | 196 MB → 139 MB |
| Swap usado: antes → máximo | 1.347 MB → 1.397 MB |

El VPS tiene 957 MB y ya va justo (OpenClaw ocupa ~370 MB). Sin Prefect el job cabe. Con Prefect, solo importarlo ya supera los 100 MB y arranca un servidor temporal, por eso Francisco eligió `--no-prefect`.

Tests: también `tests/pipelines/test_no_prefect.py` (7): reintentos con sus esperas, condición de reintento, `return_state`, SIGTERM sin tragarse, y el pipeline con `PIPELINE_NO_PREFECT=1` calcula las mismas filas sin importar Prefect.
