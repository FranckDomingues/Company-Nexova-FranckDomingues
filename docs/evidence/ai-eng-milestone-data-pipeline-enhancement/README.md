# Evidencia — Mejora del pipeline: subflows, tests y dashboard (Hito 6, parte 3)

Pipeline y tests en el **entorno del pipeline** (`data/pipelines/requirements-dev.txt`), PostgreSQL local para las corridas y Supabase **Nexova-test** solo en lectura para el dashboard con datos reales. No se tocó `telemetry_events`, `services/telemetry/` ni la configuración de despliegue.

| Archivo | Qué demuestra |
|---|---|
| `refactor-equivalence.txt` | Tras dividir el flow en subflows, la corrida sobre los mismos datos da `rows_upserted 0`, `rows_unchanged 7` y la **misma huella md5** del destino (27 filas). La lista de `Beginning subflow run` muestra los 4 subflows bajo el flow principal. |
| `run-cli.txt` | `python data/pipelines/pipeline.py` (CLI de la Parte 2, sin cambios) → exit 0, conciliación `ok`. |
| `subflows-standalone.txt`, `subflows-standalone.py` | `extract_weekly_performance_sources`, `transform_weekly_office_program_kpis` y `load_weekly_office_program_performance` llamados **por separado**, cada uno como su propio flow run, con entradas y salidas explícitas. |
| `pytest-pipelines.txt` | `python -m pytest tests/pipelines/test_pipeline.py` → 10 passed. Con `test_subflows.py` → 12 passed. |
| `mutation.txt` | Aislamiento: `env -i` sin `DATABASE_URL` y `PREFECT_API_URL` hacia un puerto cerrado → 10 passed. 5 mutaciones de la transformación (÷10 en vez de ÷100, contar otra cosa, escasez = salidas, sin deduplicar, sin defensa) → todas detectadas. |
| `frontend-tests.txt` | Backoffice: typecheck y lint OK; 197 tests passed (8 del dashboard; la suite en vivo se omite por defecto). |
| `dashboard-local-pg.png`, `dashboard-local-pg.txt` | Chrome headless (CDP): sin sesión → login; con una cuenta manager → `/backoffice/inventory/reporting`, enlace «Reporte semanal» y 4 tablas con los nombres del BRIEFING. Las cifras coinciden con la verdad de dominio de la parte 2: 399,00 €, 135,00 €, 572,50 €, 390,00 US$, 5295,00 US$ y 323,60 US$. |
| `dashboard-local-pg-previous-week.png` | Navegación a la semana anterior (`?week_start=2026-11-30`). |
| `dashboard-nexova-test.png`, `dashboard-nexova-test.txt` | El mismo dashboard con la API leyendo Supabase **Nexova-test** (solo GET): 62,50 € y 1 kit en Valencia/liderazgo-basico, y el aviso de 1 pedido del inventario que no está en las cifras. |
| `dashboard-e2e.mjs` | El script de la comprobación en el navegador. |

La cuenta manager de las pruebas solo existe en una TinyDB temporal del scratchpad, no en producción.
