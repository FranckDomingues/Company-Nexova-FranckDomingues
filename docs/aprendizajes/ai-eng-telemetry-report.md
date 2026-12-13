# Reporte técnico de telemetría

- **Qué pedía el reto:**
  - Un pipeline Pandas en `services/telemetry/analysis.py` con al menos 3 métricas **técnicas**. Cada una sigue la secuencia cargar (SQL) → refinar → convertir tipos → agrupar → agregar → servir.
  - El endpoint `GET /telemetry/report`, con un período de 7 días por defecto y caché de 60 s.

- **Qué se hizo y decisiones clave:**
  - `services/telemetry/analysis.py` tiene 4 métricas: `events_per_day`, `error_rate_by_day` (por servicio), `api_failures_by_route` y `page_load_by_section`.
  - Cada métrica filtra `event_type IN (...)` y `[start, end)` **en SQL**, con una consulta SQLAlchemy Core sobre `table("telemetry_events", …)`. En Pandas extrae de `tags` con `json_normalize`, descarta las dimensiones nulas, aplica `to_datetime(utc=True)` y agrupa con `groupby().agg()`.
  - `app/telemetry/report.py`:
    - Resuelve el período **una sola vez**, con `end` truncado al minuto. Si no, cada petición por defecto tendría una clave de caché distinta y el caché nunca acertaría.
    - Guarda el resultado en el `TTLCache` de la tarea 04 (60 s, clave = período).
    - Solo pueden leerlo `manager` y `admin`.
    - Carga `analysis.py` (y Pandas) con `importlib` en la primera petición, siguiendo el patrón del analizador de incidencias. Así el contenedor de 256 MB no paga la memoria de Pandas si nadie pide el reporte.
  - Docker: `deploy/Dockerfile.api`, `services/Dockerfile` y `.dockerignore` incluyen `services/telemetry/analysis.py`.
  - **Pandas como dependencia de la API**, aprobada por Francisco: `pandas>=2.2,<3` en `pyproject.toml` y `uv.lock`, y `services/requirements.txt` regenerado con `uv export`. La condición fue no importarlo al arrancar, por la RAM del VPS. Un test arranca la API en un subproceso y comprueba que `pandas` no está en `sys.modules`.

- **Conceptos clave:**
  - *Filtrar en SQL y refinar en Pandas:* nunca se carga toda la tabla. Ejemplo: `api_failures_by_route` solo trae `api_request_failed` del período.
  - *Convertir antes de agrupar:* `pd.to_datetime(..., utc=True)` y después `.dt.strftime("%Y-%m-%d")`. Agrupar strings de fecha con zonas horarias distintas daría días equivocados sin ningún error.
  - *Inicio inclusivo, fin exclusivo:* un test pone una fila exactamente en `start` (entra) y otra en `end` (no entra).
  - *Sin bucles:* un test recorre el AST de las funciones de métrica y falla si encuentra `for`, `while` o comprensiones.
  - *Clave de caché estable:* el «ahora» por defecto se trunca al minuto.
  - *Métrica técnica, no de negocio:* volumen, errores, fallos de API y latencia de carga. No hay ventas ni conversión, aunque los datos de inventario estén en la misma tabla.
- **Comandos que conviene recordar:**
  - `cd services/api && env -u VIRTUAL_ENV uv run pytest -q tests/test_telemetry_report.py`
  - `curl -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8000/telemetry/report?start_date=2026-12-13T00:00:00Z&end_date=2026-12-14T00:00:00Z"`
- **Errores que aparecieron y cómo se resolvieron:**
  - El test de caché de la tarea 04 exigía que solo existieran dos namespaces. Se amplió para aceptar `telemetry_report`, comprobando que su clave no incluye al usuario.
  - Un total esperado mal contado en un test (15 en lugar de 14): se revisaron las filas de la ventana, una por una.
  - El sistema de permisos denegó el primer intento de cambiar el lockfile. No se forzó por otra vía: se pidió la aprobación de Francisco y después se añadió.
- **Dónde aplicarlo en el futuro:** el hito de Data Pipelines (tareas 11–13) reutiliza la misma secuencia cargar → refinar → convertir → agrupar → agregar, ya para preguntas de negocio. El patrón «período resuelto una vez + caché por período» sirve para cualquier endpoint de informes.
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| `services/telemetry/analysis.py` con ≥3 métricas independientes | 4 funciones en `METRICS`; `tests/test_telemetry_report.py` |
| Secuencia cargar (SQL) → refinar → convertir → agrupar → agregar | Código de cada función; test SQL (`event_type IN`, `timestamp >=`, `<`) |
| `to_datetime(utc=True)` antes de cualquier `groupby` temporal | `test_metric_functions_convert_timestamps_with_utc_before_grouping` |
| Sin bucles | `test_metric_functions_use_no_python_loops` (AST) |
| Lista de dicts serializable | `json.dumps` en el test; `report-2026-12-13-supabase.json` |
| `GET /telemetry/report` con fechas opcionales y 7 días por defecto | `test_default_period_is_the_last_7_days_to_the_minute`; `report-default-7-days-supabase.json` |
| Estructura `{period, metrics}` | `test_report_structure_and_explicit_period` |
| Caché en memoria con TTL de 60 s | `test_report_is_cached_for_60_seconds`; real: 1191 ms → 2 ms |
| Métricas técnicas y operacionales | Volumen, errores, fallos de API, latencia (tabla del PR) |
| Cada métrica tiene dimensión de agrupación | `date` + `event_type` / `service` / `route_template` / `route_section` |
