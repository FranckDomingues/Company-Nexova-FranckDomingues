# Diseño de un pipeline de desempeño de negocio (Hito 6, parte 1 de 3)

- **Qué pedía el reto:** diseñar, sin código de orquestación todavía, un pipeline **nuevo** que convierta `telemetry_events` en el consolidado de negocio del BRIEFING de pipelines. Ese consolidado es el "Reporte Semanal de Desempeño por Oficina y Programa" para Laura y Elena. El resultado va a una tabla del esquema `reporting` y se expone en `services/reporting/`, sin tocar el reporte técnico.

- **Qué se hizo y decisiones clave:**
  - `data/pipelines/PIPELINE_DESIGN.md`, con 14 secciones:
    - estado actual con datos reales leídos de Nexova-test, brecha y propósito en una frase;
    - extracción (SQL con ventana, forma del payload, cadencia), Mermaid + versión en texto, reglas de transformación;
    - actualizaciones y duplicados, destino, idempotencia, log, Prefect, endpoints y fuera de alcance.
  - **No hizo falta ampliar el esquema de telemetría:** `inbound_order_created` ya trae `total_cost_minor` (unidades menores, obligatorio).
  - **Deduplicación en dos capas:** por `_envelope.eventId` y por clave de negocio (`order_id`). `telemetry_events` es inmutable y no tiene restricción única por `eventId`, así que un reintento del cliente puede guardar el evento dos veces.
  - **Recálculo de semanas completas + upsert** sobre `unique (office, programme_id, week_start)`, todo en una transacción con `pg_advisory_xact_lock`. La segunda corrida tras un fallo da el mismo resultado que una limpia.
  - **`reporting.pipeline_runs`** hace tres papeles: log de auditoría (21 campos con tipo y justificación), checkpoint de fase y candado. Un índice único parcial con `status = 'running'` hace que un segundo disparo reciba 409.
  - **Prefect:**
    - flow `weekly_office_program_performance_flow`;
    - tasks `extract_source_events`, `count_domain_orders`, `transform_weekly_kpis`, `load_weekly_performance` y las de control;
    - deployment `0 5 * * 1` UTC;
    - blocks `SqlAlchemyConnector` (Supabase) y `JSON` (configuración).
  - **Endpoints de solo lectura o disparo, sin ETL:** importan de `data/pipelines/` (`get_weekly_performance`, `get_latest_run`, `trigger_manual_run`). La API nunca carga Pandas para esto; el cálculo corre en el worker de Prefect, porque el VPS solo tiene 957 MB.
  - **Checker** `data/pipelines/check_pipeline_design.py` (solo stdlib) con prueba de mutación.

- **Conceptos clave:**
  - *Idempotencia por recálculo:* no se suma "lo nuevo", se recalcula la semana entera desde una fuente inmutable y se sobrescribe. Ejemplo: un evento tardío del viernes cambia la fila de esa semana el lunes sin duplicar nada.
  - *Atomicidad de la carga:* si Supabase cae a mitad del upsert, Postgres revierte la transacción y el destino conserva la última versión buena.
  - *Clave natural frente a clave técnica:* el `id uuid` del destino no sirve para deduplicar; lo que importa es `(office, programme_id, week_start)`.
  - *Silencio frente a ausencia:* una semana sin filas solo significa "sin actividad" si hay una corrida `completed` que cubre esa semana y la conciliación con `inventory_asset_entries`/`exits` da cero.
  - *Separación de rutas:* el reporte técnico (`GET /telemetry/report`) sigue sirviendo a ingeniería. El de negocio tiene su propio esquema, módulo y audiencia.
- **Comandos que conviene recordar:**
  - `python3 data/pipelines/check_pipeline_design.py`
  - `cd services/api && env -u VIRTUAL_ENV -u DATABASE_URL .venv/bin/python ../../docs/evidence/ai-eng-milestone-data-pipeline-design/sb_pipeline_state.py` (solo lectura contra Nexova-test)
- **Errores que aparecieron y cómo se resolvieron:**
  - El BRIEFING raíz del monorepo no tiene "KPIs a medir" ni "Destination table". Esas secciones están en el BRIEFING de data pipelines del syllabus (`nexova-briefings/06-telemetry-data-pipelines__data-pipelines…`), que es la fuente que exige el enunciado.
  - Al leer los datos reales salió que 15 de 16 productos no tienen `programme_id`, así que sus órdenes no emiten los 4 eventos. Por eso el diseño incluye una conciliación contra las tablas de dominio en el log, en lugar de asumir que la telemetría está completa.
  - El render local del Mermaid no se ejecutó (la descarga de `mermaid-cli` fue denegada). El documento incluye también el flujo en texto.
- **Dónde aplicarlo en el futuro:** las partes 2 y 3 del hito (implementación en Prefect, subflows y tests) siguen este contrato. El patrón `pipeline_runs` + upsert por clave natural sirve para cualquier pipeline futuro (BRIEFING §6).
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| `data/pipelines/PIPELINE_DESIGN.md` existe, en Markdown legible | El archivo; `checker-output.txt` (11 secciones presentes) |
| Current State + brecha | §1 (con datos reales, `pipeline-state.txt`) y §2 |
| Formato de extracción (tablas, payload, cadencia) | §4.1–§4.4 |
| Propósito en una frase con entregable y KPIs del BRIEFING | §3 (el checker valida frase única, entregable, 4 KPIs y 4 eventos) |
| No modifica la ruta técnica ni escribe en `telemetry_events`; destino `reporting` + `services/reporting/` | §8.3, §14; check "technical telemetry route untouched" + "never writes to telemetry_events" |
| Diagrama con ≥ 3 etapas y nombres reales | §5 (Mermaid + texto) |
| Estrategia de actualizaciones con mecanismo concreto | §7 (dedup `eventId`/`order_id`, upsert `ON CONFLICT`, borrado de obsoletas de la ventana) |
| Idempotencia explícita en la segunda corrida | §9 (tabla corrida 1 / corrida 2) |
| Log de ejecución ≥ 5 campos con tipo y justificación | §10 (21 campos) |
| Prefect: 1 flow + ≥ 3 tasks + states | §11.1–§11.3 |
| 3 endpoints en `services/reporting/` + funciones de `data/pipelines/` | §12 |
| Consistente con los eventos y métricas del BRIEFING | El checker valida los 4 eventos y sus campos contra `docs/telemetry/event-schemas.json` |
