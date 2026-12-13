# Evidencia — Pipeline de desempeño de negocio resiliente (Hito 6, parte 2)

Primero se verificó contra un **PostgreSQL local** (Docker, base `nexova_pipeline`). Después, con la aprobación de Francisco, se aplicó `0005` **solo en Supabase Nexova-test** y el pipeline corrió sobre sus datos reales (archivos `supabase-*`). Prefect 3.9.8 vive en un **entorno aparte** (`data/pipelines/requirements.txt` → `data/pipelines/.venv`, `PIPELINE_PYTHON`): ni el lockfile ni la imagen de la API cambian.

| Archivo | Qué demuestra |
|---|---|
| `migrations.txt` | `0004` y `0005` aplicadas con `psql -1` (exit 0). `0005` aplicada dos veces (idempotente). RLS activo en `reporting.*` y sin USAGE del esquema para `anon`. |
| `seed.txt` | `scripts/seed_telemetry_briefing.py --with-events`: los datos del BRIEFING §5 a través de la API real, y 32 eventos guardados por el `POST /telemetry/events` real (14 entradas, 14 salidas + 1 reintento con el mismo `eventId`, 2 escaseces, 1 variación). |
| `run1.txt` | `python data/pipelines/pipeline.py` → exit 0: 32 eventos, 1 deduplicado, 6 filas, conciliación `ok`. |
| `kpi-crosscheck.txt` | Los 4 KPIs del destino frente a la verdad de dominio, calculada aparte desde `inventory_asset_entries/exits`: **0 diferencias**, 0 duplicados por clave natural, huella md5 del destino. |
| `run2.txt` | Segunda corrida sobre los mismos datos: `transform_weekly_kpis` → `Cached`, `rows_upserted 0`, `rows_unchanged 6` y la **misma huella md5** (incluye `id` y `computed_at`). |
| `late-event.txt` | Un evento tardío (timestamp de la semana anterior) llega por el endpoint real. |
| `run3-fault.txt` | `PIPELINE_FAULT_INJECTION=load_after_upsert`: 2 reintentos de la carga a 60 s, después `Failed` y exit 1. El destino conserva exactamente la huella anterior (rollback); el log dice `failed` en la fase `load`. |
| `run4-after-fault.txt`, `kpi-after-fault.txt` | La corrida siguiente termina el trabajo: `rows_upserted 1` (la semana tardía), las otras 6 filas sin tocar (mismo `computed_at`) y 0 duplicados. |
| `run5-optional-fail.txt` | `PIPELINE_FAULT_INJECTION=snapshot`: `export_eval_snapshot` falla (`return_state=True`) y el flow termina `Completed`; queda en `optional_steps`. |
| `pipeline-runs.txt` | `reporting.pipeline_runs` de todas las corridas: inicio, fin, registros procesados, estado y error. |
| `pytest-pg-local.txt` | `tests/test_pipeline_postgres_local.py` (opt-in): 4/4. Doble corrida idéntica, carga fallida sin efecto + recuperación, paso opcional que falla, segunda corrida concurrente rechazada. |
| `pytest-api.txt` | Suite de la API sin los tests en vivo: 233 passed, 9 skipped (incluye `test_pipeline_transform.py` y `test_reporting.py`). |
| `api-e2e.txt` | API local con usuario manager: `POST /reporting/pipeline-runs` → 202 y otra vez → 409; `GET /reporting/pipeline-runs/latest` → completed con metadata; `GET /reporting/weekly-office-program-performance` → contrato del BRIEFING §6; lunes inválido → 422. |
| `supabase-0005.txt` | `0005` en Nexova-test (comprobación de ref antes, sin mostrar la URL), aplicada dos veces: mismas tablas, restricciones e índices; RLS activo; `anon`/`authenticated` sin USAGE ni SELECT; `telemetry_events` intacta. |
| `supabase-run1.txt`, `supabase-run2.txt` | `data/pipelines/.venv/bin/python data/pipelines/pipeline.py` sobre los datos reales: exit 0 (3 eventos, 1 fila); la 2.ª corrida → `transform` `Cached`, `rows_upserted 0`, `rows_unchanged 1`. |
| `supabase-state.txt` | Destino tras cada corrida: misma huella md5 y 0 duplicados. Verdad de dominio en solo lectura: 5 × 12,50 € = 62,50 €, 1 salida, 1 escasez. La conciliación marca `gap` por la entrada +1 de la verificación de RLS (sin evento de frontend), sin ocultarla. |
| `supabase-api-e2e.txt` | API local → Nexova-test con `PIPELINE_PYTHON`: 202 → 409 → corrida `completed` con su metadata; KPIs con el contrato del BRIEFING §6; miércoles → 422; sin token → 401. |

La imagen de producción de la API (`deploy/Dockerfile.api`) **no cambia**: no copia `services/reporting/` ni `data/`, y la API arranca sin registrar esas rutas (`test_api_starts_without_services_reporting`). Sin `data/pipelines`, los endpoints responden 503 (`test_without_data_pipelines_the_endpoints_answer_503`).
