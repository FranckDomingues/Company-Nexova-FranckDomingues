# Evidencia — Procesos en segundo plano: script nocturno de telemetría (DEV-53)

Todo corrió contra el **PostgreSQL local** (Docker, base `nexova_pipeline`) con el pipeline real del Hito 6, lanzado como subproceso con el intérprete de su entorno (`PIPELINE_PYTHON`). `0006` **no** se aplicó en Supabase.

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
| `csv-sample.txt` | `data/raw/telemetry_2026-12-13.csv`: cabecera y primeras filas; 32 filas = las de `telemetry_events` de ese día UTC. |

Tests: `services/api/tests/test_nightly_export.py` (12, en CI, con SQLite) y la suite de la API completa (245 passed sin los tests en vivo).
