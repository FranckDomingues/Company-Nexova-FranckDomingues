# PIPELINE_DESIGN — Reporte Semanal de Desempeño por Oficina y Programa

> Hito 6:
> - **Parte 1 (diseño):** este documento.
> - **Parte 2 (implementado):** `data/pipelines/pipeline.py` + `services/reporting/`; ejecución en §15.
> - **Parte 3:** subflows, tests y dashboard.
>
> Donde la implementación ajustó el diseño, se indica con **(Parte 2)**.
>
> **Fuentes de autoridad:**
> - BRIEFING de data pipelines de Nexova (`nexova-pipeline-BRIEFING`, §1–§7): entregable, KPIs, agregación, tabla de destino y endpoints.
> - BRIEFING de telemetría (§3 métricas obligatorias, §6 restricciones).
> - Catálogo de eventos implementado: [`docs/telemetry/event-schemas.json`](../../docs/telemetry/event-schemas.json) y [`docs/telemetry/telemetry-plan.md`](../../docs/telemetry/telemetry-plan.md).
>
> Todos los nombres de eventos, campos y tablas de este documento existen hoy en el monorepo, salvo los marcados como **(nuevo)**.

## Índice

1. [Estado actual](#1-estado-actual)
2. [Brecha de negocio](#2-brecha-de-negocio)
3. [Propósito](#3-propósito)
4. [Formato de extracción](#4-formato-de-extracción)
5. [Flujo de datos](#5-flujo-de-datos)
6. [Transformación: reglas exactas](#6-transformación-reglas-exactas)
7. [Registros que se actualizan y duplicados](#7-registros-que-se-actualizan-y-duplicados)
8. [Destino: esquema `reporting`](#8-destino-esquema-reporting)
9. [Idempotencia](#9-idempotencia)
10. [Log de ejecución](#10-log-de-ejecución-reportingpipeline_runs)
11. [Mapeo a Prefect](#11-mapeo-a-prefect)
12. [Integración con la aplicación](#12-integración-con-la-aplicación-servicesreporting)
13. [Respuestas a las preguntas guía](#13-respuestas-a-las-preguntas-guía)
14. [Fuera de alcance de la v1](#14-fuera-de-alcance-de-la-v1)
15. [Ejecución y frecuencia (Parte 2)](#15-ejecución-y-frecuencia-parte-2)
16. [Subflows, tests y dashboard (Parte 3)](#16-subflows-tests-y-dashboard-parte-3)

---

## 1. Estado actual

### 1.1 Qué eventos se capturan

- **Captura:** `TelemetryService` del backoffice (`uis/backoffice/inventory/src/services/`).
  - Emite 17 de los 34 eventos del plan, todos vía `track()`.
  - Envía en lotes cada 10 s o cada 20 eventos, y con `sendBeacon` al cerrar la página.
  - Si falla, reintenta con backoff de 1/2/4 s.
- **Datos que calcula la API:** en la respuesta 201 de las órdenes, la API devuelve `cost_variance` y `threshold_crossed`. El backoffice convierte esos campos en eventos.
- **Los 4 eventos que alimentan este pipeline** son métricas obligatorias del BRIEFING de telemetría. Todos están implementados con estos campos de `properties`:

| `event_type` | Se emite cuando… | Campos de `properties` que usa el pipeline |
|---|---|---|
| `inbound_order_created` | 201 de `POST /inventory/orders/inbound` | `office`, `programme_id`, `currency`, `order_id`, `total_cost_minor` (y `unit_cost_minor`, `quantity`, `product_id`) |
| `outbound_order_created` | 201 de `POST /inventory/orders/outbound` | `office`, `programme_id`, `currency`, `order_id`, `quantity`, `recipient_type`, `exit_type` |
| `stock_threshold_triggered` | Una salida cruza hacia abajo `min_stock` (`threshold_crossed: true`) | `office`, `programme_id`, `currency`, `trigger_order_id`, `product_id`, `stock_before`, `stock_after`, `threshold` |
| `kit_cost_variance_detected` | El `unit_cost_minor` de una entrada se desvía más del 10 % de la mediana de las 5 órdenes previas (mismo producto, proveedor y oficina) | `office`, `programme_id`, `currency`, `order_id`, `variance_pct`, `direction` |

**Chequeo de esquema (BRIEFING de pipelines §3):** `inbound_order_created` ya lleva el costo. Lo trae en `total_cost_minor` y `unit_cost_minor`, enteros en unidades menores de la moneda de la oficina, y es obligatorio y no nulo. Así que **no hace falta añadir campos** a ningún evento.

### 1.2 Dónde se almacenan

- **Endpoint:** `POST /telemetry/events` (`services/api/app/telemetry/router.py`).
  - Valida cada evento contra el esquema.
  - Guarda los válidos en **un** INSERT multi-fila en `public.telemetry_events` (Supabase **Nexova-test**, migración `infra/migrations/0003_telemetry_events.sql`).
- **Filas:** cada fila tiene `id` (uuid del servidor), `timestamp`, `service`, `event_type`, `level`, `value`, `message` y `tags jsonb`. `tags` = `properties` + `_envelope` {`eventId`, `sessionId`, `userId`, `schemaVersion`, `requestId`, `source`, `environment`, `appVersion`}.
- **Inmutabilidad:** los triggers rechazan UPDATE, DELETE y TRUNCATE. RLS está activo sin políticas.
- **Sin clave única de negocio:** `eventId` vive en `tags->'_envelope'` y no tiene restricción única. Un reintento del cliente puede guardar dos veces el mismo evento (ver §7).
- **Tablas de dominio (fuente de verdad de las órdenes):**
  - `inventory_assets` (`office`, `category`, `programme_id`, `min_stock`);
  - `inventory_asset_entries` (`unit_cost_minor`, `supplier_id`, `office`, `created_at`);
  - `inventory_asset_exits` (`recipient_type`, `exit_type`, `office`, `created_at`).

  Las tres tienen RLS desde la migración `0004`.

**Lectura real de Nexova-test (2026-12-13, transacción de solo lectura, [`docs/evidence/ai-eng-milestone-data-pipeline-design/pipeline-state.txt`](../../docs/evidence/ai-eng-milestone-data-pipeline-design/pipeline-state.txt)):**
- 22 filas en `telemetry_events`.
- De los 4 eventos fuente: 1 `inbound_order_created`, 1 `outbound_order_created` y 1 `stock_threshold_triggered`, todos de `valencia` / `liderazgo-basico` / `EUR`. Todavía no hay ningún `kit_cost_variance_detected`, porque requiere al menos 3 órdenes previas del mismo producto, proveedor y oficina.
- Solo 1 de 16 productos tiene `programme_id`. Los 15 productos legados no lo tienen, y el catálogo del backoffice declara `programme_id` como no nulo, así que **sus órdenes no generan estos eventos**. Lo trata la conciliación de §10.
- El esquema `reporting` no existe todavía.

### 1.3 Qué responde ya el reporte técnico

- **Qué es:** `GET /telemetry/report`, que llama a `services/telemetry/analysis.py`.
  - Ventana por defecto de 7 días, caché de 60 s, solo manager/admin.
  - Sirve al **equipo de ingeniería**.
- **Sus 4 métricas técnicas:**

| Métrica | Pregunta que responde |
|---|---|
| `events_per_day` | ¿Cuántos eventos llegan por día y de qué tipo? (salud de la captura) |
| `error_rate_by_day` | ¿Qué proporción de eventos son `level = error`? |
| `api_failures_by_route` | ¿Qué rutas de la API fallan más? |
| `page_load_by_section` | ¿Qué secciones del backoffice cargan lento? |

Este documento **no modifica** `services/telemetry/analysis.py` ni `GET /telemetry/report`.

## 2. Brecha de negocio

El BRIEFING (§1) pide que Laura (CEO) abra **cada lunes** un consolidado que hoy no existe y que el reporte técnico no puede dar:

| Pregunta de Laura y Elena (KPI del BRIEFING) | ¿La responde `GET /telemetry/report`? | Por qué no |
|---|---|---|
| ¿Cuánto gastó cada oficina en material por programa esta semana? (**Costo de material por oficina/programa**) | No | No suma `total_cost_minor`, no agrupa por `office` × `programme_id` y mezclaría EUR con USD. |
| ¿Cuántos kits llegaron realmente a las personas? (**Kits entregados**) | No | Cuenta eventos por día y tipo, no `outbound_order_created` por oficina y programa. |
| ¿Cuántas veces un programa se quedó por debajo del mínimo? (**Frecuencia de escasez**) | No | No filtra `stock_threshold_triggered` ni agrega por programa. |
| ¿Cuántas veces un proveedor subió el costo de forma anómala? (**Frecuencia de variación de costo**) | No | No lee `kit_cost_variance_detected`. |

Además, el reporte técnico es una consulta al vuelo con 60 s de caché. No hay histórico semanal persistido, ni auditoría de cuándo se calculó cada número, ni manera de recalcular una semana cuando llegan eventos tardíos. Para eso hace falta un pipeline dedicado con destino propio.

## 3. Propósito

> **Producir cada lunes por la mañana el "Reporte Semanal de Desempeño por Oficina y Programa" que leen Laura (CEO) y Elena (Gerente de L&D): una fila por `office` × `programme_id` × semana ISO en `reporting.weekly_office_program_performance`, con los KPIs del BRIEFING *Costo de material por oficina/programa* (`total_material_cost`), *Kits entregados* (`kits_delivered_count`), *Frecuencia de escasez* (`shortage_events_count`) y *Frecuencia de variación de costo* (`cost_variance_events_count`), calculados en la moneda local de cada oficina a partir de las métricas obligatorias de telemetría `inbound_order_created`, `outbound_order_created`, `stock_threshold_triggered` y `kit_cost_variance_detected`.**

Cualquier etapa que no contribuya a esa tabla queda fuera de la v1 (§14).

## 4. Formato de extracción

### 4.1 Tablas de origen

| Origen | Para qué | Modo |
|---|---|---|
| `public.telemetry_events` | Única fuente de los 4 KPIs | **Solo lectura** (`SET TRANSACTION READ ONLY`). El pipeline nunca escribe aquí. |
| `public.inventory_asset_entries` + `public.inventory_assets` | Conciliación: entradas reales por oficina y semana frente a los `inbound_order_created` recibidos | Solo lectura |
| `public.inventory_asset_exits` + `public.inventory_assets` | Conciliación: salidas reales frente a los `outbound_order_created` | Solo lectura |

Las tablas de dominio **no** alimentan los KPIs. Solo sirven para detectar captura perdida (§10, `reconciliation`). Mezclarlas en el cálculo crearía dos verdades distintas para el mismo número.

### 4.2 Consulta de extracción

Se ejecuta con un SELECT acotado por ventana; nunca se lee la tabla entera:

```sql
SELECT id, "timestamp", event_type, tags
FROM public.telemetry_events
WHERE event_type IN ('inbound_order_created', 'outbound_order_created',
                     'stock_threshold_triggered', 'kit_cost_variance_detected')
  AND "timestamp" >= :window_start      -- lunes 00:00 UTC de la semana más antigua a recalcular
  AND "timestamp" <  :window_end;       -- lunes 00:00 UTC de la semana siguiente a la última
```

Usa los índices existentes `ix_telemetry_events_event_type` e `ix_telemetry_events_timestamp`. La ventana se filtra por `timestamp`, el momento del hecho que envía el cliente, y no por la hora de recepción. Así un evento tardío cae en su semana real (§7.2).

### 4.3 Forma del payload

Una fila de `telemetry_events` tal como la devuelve la extracción. Ejemplo real del esquema; los valores son ilustrativos:

```json
{
  "id": "5b0c…",                                 // uuid del servidor
  "timestamp": "2026-12-14T09:12:31.000Z",       // momento del hecho (UTC)
  "event_type": "inbound_order_created",
  "tags": {
    "office": "valencia",
    "product_id": 275,
    "product_category": "training_kit",
    "programme_id": "liderazgo-basico",
    "quantity": 5,
    "currency": "EUR",
    "order_id": 812,
    "supplier_id": 3,
    "unit_cost_minor": 1250,
    "total_cost_minor": 6250,                    // 62,50 EUR
    "stock_after": 6,
    "_envelope": {
      "eventId": "0f8e…", "sessionId": "…", "userId": "…", "requestId": "…",
      "schemaVersion": "1.0.0", "source": "backoffice_web",
      "environment": "production", "appVersion": "…"
    }
  }
}
```

La extracción aplana `tags` a columnas con `pandas.json_normalize`, igual que `_tag_columns` del reporte técnico pero en código propio de `data/process/`. El reporte técnico no se reutiliza ni se toca.

### 4.4 Cadencia

| Qué | Cadencia |
|---|---|
| Llegada a `telemetry_events` | Casi en tiempo real: lotes cada ≤ 10 s mientras el backoffice está abierto. Al cerrar la pestaña, `sendBeacon`. Los reintentos del cliente pueden traer eventos con minutos de retraso. |
| Corrida programada del pipeline | **Lunes 05:00 UTC** (06:00 en Valencia en invierno, 00:00 en Miami). Recalcula la semana ISO recién cerrada y la anterior (`lookback_weeks = 2`), para absorber eventos tardíos. El número queda listo "la mañana del lunes" para ambas oficinas. |
| Corrida manual | `POST /reporting/pipeline-runs` (Laura o Elena desde el backoffice, o un ingeniero). Recalcula por defecto la semana en curso y la anterior. |
| Backfill | Flow opcional `backfill_weekly_office_program_performance` para un rango de semanas. Se ejecuta a mano tras una corrección (§11). |

## 5. Flujo de datos

```mermaid
flowchart LR
    subgraph SRC["Fuente (solo lectura) · Supabase Nexova-test"]
        TE[("public.telemetry_events<br/>inbound_order_created · outbound_order_created<br/>stock_threshold_triggered · kit_cost_variance_detected")]
        DOM[("public.inventory_asset_entries<br/>public.inventory_asset_exits<br/>public.inventory_assets")]
    end

    subgraph EXTRACT["1 · Extracción — subflow extract_weekly_performance_sources"]
        E1["SELECT por event_type y ventana de timestamp<br/>[window_start, window_end)"]
        E2["count_domain_orders<br/>(entradas y salidas reales por office/semana)"]
    end

    subgraph TRANSFORM["2 · Transformación — subflow transform_weekly_office_program_kpis (data/process)"]
        T1["json_normalize(tags)"]
        T2["Deduplicar:<br/>1) _envelope.eventId<br/>2) clave de negocio (order_id / trigger_order_id)"]
        T3["Validar: office ∈ {valencia, miami},<br/>currency = EUR/USD según office,<br/>programme_id presente"]
        T4["week_start = lunes ISO (UTC)<br/>groupby office × programme_id × week_start"]
        T5["total_material_cost = Σ total_cost_minor / 100<br/>kits_delivered_count · shortage_events_count<br/>cost_variance_events_count · currency"]
    end

    subgraph LOAD["3 · Carga — subflow load_weekly_office_program_performance"]
        L1["BEGIN · pg_advisory_xact_lock"]
        L2["INSERT … ON CONFLICT (office, programme_id, week_start)<br/>DO UPDATE"]
        L3["Borrar combinaciones obsoletas<br/>solo de las semanas recalculadas"]
        L4["COMMIT"]
    end

    DST[("reporting.weekly_office_program_performance")]
    RUNS[("reporting.pipeline_runs")]
    API["services/reporting/<br/>GET /reporting/weekly-office-program-performance<br/>GET /reporting/pipeline-runs/latest<br/>POST /reporting/pipeline-runs"]

    TE --> E1 --> T1 --> T2 --> T3 --> T4 --> T5 --> L1 --> L2 --> L3 --> L4 --> DST
    DOM --> E2 -. conciliación .-> RUNS
    T3 -. rechazados .-> RUNS
    L4 -. rows_upserted · status .-> RUNS
    DST --> API
    RUNS --> API
```

Versión en texto, por si el visor no renderiza Mermaid:

```text
public.telemetry_events (4 event_type, ventana por timestamp)        public.inventory_asset_entries/exits
        │  [1 EXTRACCIÓN] extract_weekly_performance_sources: extract_source_events + count_domain_orders (READ ONLY)
        ▼                                                                       ▼
  DataFrame crudo ──► [2 TRANSFORMACIÓN] transform_weekly_office_program_kpis   conteos reales por office/semana
                       json_normalize → dedup eventId + order_id →             │
                       validar office/currency/programme → week_start →        │ (conciliación)
                       groupby office × programme_id × week_start              │
        ▼                                                                       │
  DataFrame agregado ──► [3 CARGA] load_weekly_office_program_performance        │
                       1 transacción: advisory lock → UPSERT ON CONFLICT →      │
                       borrar obsoletas de la ventana → COMMIT                  │
        ▼                                                                       ▼
reporting.weekly_office_program_performance        reporting.pipeline_runs (log de cada corrida)
        └──────────────────────────► services/reporting/ (3 endpoints) ◄───────┘
```

## 6. Transformación: reglas exactas

Funciones puras de Pandas en **`data/process/weekly_office_program_performance.py`** (nuevo). Reciben un DataFrame y devuelven un DataFrame, sin I/O, para poder testearlas en la Parte 3 sin base de datos.

| Paso | Regla | Motivo |
|---|---|---|
| 1. Aplanar | `json_normalize(tags)` → columnas `office`, `programme_id`, `currency`, `order_id`, `trigger_order_id`, `product_id`, `total_cost_minor`, `_envelope.eventId`… | Los KPIs viven en `properties`. |
| 2. Deduplicar por evento | `drop_duplicates("_envelope.eventId", keep="first")` tras ordenar por `timestamp` e `id` | Un reintento del cliente guarda dos filas con el mismo `eventId` (§7.1). |
| 3. Deduplicar por hecho de negocio | `inbound_order_created`, `outbound_order_created` y `kit_cost_variance_detected`: única por (`event_type`, `order_id`). `stock_threshold_triggered`: única por (`trigger_order_id`, `product_id`) cuando `trigger_order_id` no es nulo; si es nulo, por `eventId`. | Una misma orden emitida dos veces con distinto `eventId` (dos pestañas, doble clic) es **un** hecho. `order_id` es el `id` de `inventory_asset_entries` o `inventory_asset_exits`. |
| 4. Validar | Se rechaza la fila si `office ∉ {valencia, miami}`, si falta `programme_id`, o si `currency` no coincide con la oficina (`valencia → EUR`, `miami → USD`). Las rechazadas se cuentan en `events_rejected` y sus `eventId` (máx. 50) van a `error_details`. | BRIEFING §7: nunca mezclar monedas en una fila. Un evento incoherente no debe contaminar el KPI en silencio. |
| 5. Semana | `week_start = (timestamp UTC).normalize() - weekday días` → lunes ISO, tipo `date` | BRIEFING §4: `week_start` es el lunes de la semana ISO, en UTC. |
| 6. Agregar | `groupby(["office", "programme_id", "week_start"])` | Grano del BRIEFING §4. |
| 7. KPIs | `total_material_cost = Σ total_cost_minor / 100` (solo `inbound_order_created`, `numeric` con 2 decimales). `kits_delivered_count` = nº de `outbound_order_created`. `shortage_events_count` = nº de `stock_threshold_triggered`. `cost_variance_events_count` = nº de `kit_cost_variance_detected`. `currency` = `EUR` o `USD` según la oficina. | Mapeo uno a uno KPI ↔ columna (BRIEFING §2 y §4). EUR y USD tienen 2 decimales; no se convierte moneda (v2). |
| 8. Completar | Una combinación con actividad en cualquiera de los 4 eventos genera fila, con el resto de contadores en 0. No se inventan filas para combinaciones sin ningún evento. | Distinguir "0 kits" (hubo actividad, ninguna entrega) de "sin datos" (§13, pregunta 4). |

**Decisión sobre `kits_delivered_count`:** cuenta **órdenes** de salida, no unidades (`quantity`). El BRIEFING define el KPI como "conteo de `outbound_order_created` de la semana", así que se respeta literalmente. La suma de unidades queda anotada como posible KPI v2.

**Decisión sobre `programme_id`:** se usa el valor **del evento**, una instantánea del momento del hecho, y no el `programme_id` actual del producto. Si un producto se reasigna de programa, las semanas pasadas no cambian de dueño.

## 7. Registros que se actualizan y duplicados

`telemetry_events` es **append-only**: los triggers impiden UPDATE y DELETE, así que la fuente nunca modifica una fila existente. En el caso de Nexova, lo que equivale a "registros que se actualizan" llega de otras tres formas. La estrategia es concreta para cada una:

### 7.1 Duplicados del mismo evento (reintentos del cliente)

- **Cómo llega:** `TelemetryService` reintenta con backoff y usa `sendBeacon` al cerrar. Si el primer POST se guardó pero la respuesta se perdió, el reintento inserta **otra fila** con el mismo `_envelope.eventId`. La tabla no tiene restricción única sobre él.
- **Mecanismo:** deduplicación en la transformación por `eventId` y, después, por clave de negocio (§6, pasos 2 y 3).
- La fuente no se toca, porque es inmutable por diseño. La deduplicación vive en el pipeline, que es quien produce el número de negocio.
- *Mejora futura (fuera de este hito):* un índice único parcial sobre `(tags->'_envelope'->>'eventId')` más `ON CONFLICT DO NOTHING` en la ingesta. Cambia la ruta de telemetría, así que necesita su propia migración revisada.

### 7.2 Eventos tardíos que cambian una semana ya publicada

- **Cómo llega:** un evento con `timestamp` del viernes se guarda el lunes a las 04:58, o después de publicado el reporte (navegador offline que reintenta).
- **Mecanismo: recálculo de ventana + upsert por la clave natural.** Cada corrida recalcula **semanas completas**, nunca incrementos:
  - el lunes: la semana cerrada y la anterior (`lookback_weeks = 2`);
  - un backfill: el rango que se pida.

  Cada fila resultante se escribe con `INSERT … ON CONFLICT (office, programme_id, week_start) DO UPDATE`, apoyado en el `unique` del BRIEFING (§8). Recalcular la semana entera desde la fuente inmutable da el valor correcto, sin sumar dos veces lo ya contado. `computed_at` registra cuándo cambió, y `pipeline_runs` registra qué corrida lo cambió.

### 7.3 Combinaciones que desaparecen al recalcular

- **Cómo pasa:** un evento rechazado o deduplicado en una corrida posterior puede hacer que una combinación oficina-programa de una semana recalculada ya no tenga actividad.
- **Mecanismo:** dentro de la **misma transacción** del upsert, se borran de `reporting.weekly_office_program_performance` las filas de **las semanas recalculadas** cuya clave no está en el resultado nuevo.

  ```sql
  DELETE FROM reporting.weekly_office_program_performance
  WHERE week_start = ANY(:recomputed_weeks)
    AND (office, programme_id, week_start) NOT IN (SELECT office, programme_id, week_start FROM tmp_new_rows);
  ```

  Solo afecta a la tabla derivada del propio pipeline, nunca a `telemetry_events` ni a las tablas de dominio. El número de filas borradas se guarda en `rows_removed`.

## 8. Destino: esquema `reporting`

Tablas **nuevas**, en un esquema dedicado, creadas por una migración propia: [`infra/migrations/0005_reporting_schema.sql`](../../infra/migrations/0005_reporting_schema.sql) (Parte 2). Este pipeline **nunca** escribe en `telemetry_events`.

### 8.1 Tabla de destino (nombre y DDL exactos del BRIEFING §5)

```sql
create schema if not exists reporting;

create table reporting.weekly_office_program_performance (
  id uuid primary key default gen_random_uuid(),
  office text not null,
  programme_id text not null,
  week_start date not null,
  total_material_cost numeric not null default 0,
  kits_delivered_count integer not null default 0,
  shortage_events_count integer not null default 0,
  cost_variance_events_count integer not null default 0,
  currency text not null,
  computed_at timestamptz not null default now(),
  unique (office, programme_id, week_start)
);
```

La migración añade, sin cambiar las columnas del BRIEFING:
- RLS sin políticas y `REVOKE ALL` para `anon` y `authenticated` (mismo patrón que `0003` y `0004`);
- `CHECK (office IN ('valencia','miami'))`, `CHECK (currency IN ('EUR','USD'))` y `CHECK ((office = 'valencia' AND currency = 'EUR') OR (office = 'miami' AND currency = 'USD'))`, como última barrera contra mezclar monedas;
- un índice en `week_start`.

### 8.2 Tabla de control y log: `reporting.pipeline_runs` (nuevo)

Definida en §10. Es a la vez log de auditoría, checkpoint de fase y candado contra corridas concurrentes.

### 8.3 Separación respecto a la ruta técnica

| | Ruta técnica (existente, no se toca) | Este pipeline (nuevo) |
|---|---|---|
| Código | `services/telemetry/analysis.py` | `data/pipelines/pipeline.py` (+ `reporting_store.py`, `queries.py`, `triggers.py`) + `data/process/weekly_office_program_performance.py` |
| Endpoint | `GET /telemetry/report` | `services/reporting/`: `GET /reporting/weekly-office-program-performance`, `GET /reporting/pipeline-runs/latest`, `POST /reporting/pipeline-runs` |
| Destino | Ninguno (consulta al vuelo + caché 60 s) | `reporting.weekly_office_program_performance`, `reporting.pipeline_runs` |
| Audiencia | Ingeniería | Laura (CEO) y Elena (L&D) |
| Relación con `telemetry_events` | Lee | Lee en solo lectura; **nunca** escribe |

## 9. Idempotencia

**Garantía:** correr el pipeline N veces sobre la misma ventana deja `reporting.weekly_office_program_performance` exactamente igual que una sola corrida limpia, haya fallado o no una corrida intermedia.

Se apoya en cuatro mecanismos:

1. **Fuente inmutable y extracción determinista.** `telemetry_events` no admite UPDATE ni DELETE, y la ventana se define por semanas ISO cerradas. Dos extracciones de la misma ventana devuelven el mismo conjunto, más los tardíos legítimos que hayan llegado. La deduplicación de §6 es determinista: orden por `timestamp`, `id` y `keep="first"`.
2. **Carga atómica en una sola transacción.** Todo esto va en **un** `BEGIN … COMMIT`:
   - `pg_advisory_xact_lock(hashtext('reporting.weekly_office_program_performance'))`;
   - el `INSERT … ON CONFLICT DO UPDATE` de todas las filas;
   - el borrado de combinaciones obsoletas de las semanas recalculadas.
3. **Upsert sobre el `unique (office, programme_id, week_start)`.** Aunque una carga se hiciera en varias transacciones (p. ej. por semana en un backfill grande), es imposible duplicar una fila. La restricción lo impide, y el `DO UPDATE` sobrescribe con valores recalculados desde la fuente: iguales si nada cambió, corregidos si llegaron tardíos.
4. **El estado de la corrida va en una transacción aparte.** `pipeline_runs` se escribe con commits propios, así que un fallo de la carga queda registrado aunque los datos se reviertan.

**Qué pasa exactamente en la segunda corrida tras un fallo durante la carga:**

| Momento | Corrida 1 (falla) | Corrida 2 (reintento) |
|---|---|---|
| Inicio | Fila en `pipeline_runs`: `status = 'running'`, `phase = 'extract'` | Antes de empezar, busca corridas `running` con `heartbeat_at` de más de 15 min y las marca `status = 'failed'`, `error_message = 'abandoned: no heartbeat'`. Luego crea su propia fila con un `run_id` nuevo. |
| Extracción y transformación | Termina; `phase = 'load'` y `rows_computed = 412` | Repite extracción y transformación desde cero: el resultado intermedio no se persiste y la fuente es inmutable. Obtiene las mismas 412 filas (o más, si llegaron tardíos). |
| Carga | Tras el upsert de 250 filas se cae Supabase (timeout del pooler). **Postgres revierte la transacción entera**: en la tabla de destino no queda **ninguna** de las 250 filas de esta corrida y siguen intactos los valores de la última corrida buena. Prefect marca la task `Failed` → el flow pasa a `Failed` y el hook `on_failure` deja `status = 'failed'`, `phase = 'load'` y el error. | El advisory lock garantiza que es la única cargando. Hace el upsert de las 412 filas y el borrado de obsoletas, y hace COMMIT. Las filas que ya existían de corridas buenas anteriores se actualizan **en su sitio** (mismo `id`, nuevo `computed_at`); no aparece ninguna fila nueva duplicada. |
| Fin | — | `status = 'completed'`, `phase = 'done'`, `rows_upserted = 412`. El dashboard lee de una tabla que nunca estuvo a medias. |

Si el proceso muere sin poder ejecutar `on_failure` (OOM, reinicio del worker), la transacción de datos también se revierte, porque Postgres revierte cualquier transacción no confirmada al cerrarse la conexión. La fila de `pipeline_runs` queda `running` hasta que la siguiente corrida la marca `failed` por falta de heartbeat. Nunca hay dos verdades a la vez.

**Corridas concurrentes** (el cron del lunes y un clic en "Correr ahora"):
- Un índice único parcial `ON reporting.pipeline_runs (pipeline_name) WHERE status = 'running'` impide registrar dos corridas activas. `POST /reporting/pipeline-runs` responde **409** con el `run_id` en curso.
- Si aun así coincidieran dos cargas (p. ej. una corrida abandonada que revive), el `pg_advisory_xact_lock` las serializa. La segunda espera y aplica sus valores recalculados, y el resultado es igual de correcto.

## 10. Log de ejecución: `reporting.pipeline_runs`

Una fila por corrida, escrita al inicio y actualizada en cada cambio de fase:

| Campo | Tipo | Por qué es necesario para auditar en producción |
|---|---|---|
| `run_id` | `uuid` PK | Identifica la corrida de punta a punta: `POST /reporting/pipeline-runs` lo devuelve, el dashboard lo muestra y los logs de Prefect lo llevan como tag. Sin él no se puede decir qué corrida produjo un número. |
| `pipeline_name` | `text` | `'weekly_office_program_performance'`. El mismo log sirve a futuros pipelines (BRIEFING §6) y al índice de concurrencia. |
| `prefect_flow_run_id` | `uuid` | Enlaza con el flow run de Prefect (estados, reintentos y logs de cada task) para investigar un fallo. |
| `trigger` | `text` (`scheduled` · `manual` · `backfill`) | Distingue la corrida del lunes de un disparo manual. Si un número cambió un martes, explica por qué. |
| `requested_by` | `text` nulo (`user_uuid` del usuario autenticado; nunca email ni nombre) | Trazabilidad de quién disparó una corrida manual. Coherente con BRIEFING §6: todo cambio es trazable a un usuario. |
| `status` | `text` (`running` · `completed` · `failed`) | Estado final que lee `GET /reporting/pipeline-runs/latest`. Sin él no se distingue "el pipeline no corrió" de "corrió sin actividad" (§13, pregunta 4). |
| `phase` | `text` (`extract` · `transform` · `load` · `done`) | Checkpoint: dice en qué etapa murió una corrida fallida (p. ej. `load` = la transformación fue bien y falló Supabase). |
| `started_at` | `timestamptz` | Cuándo empezó. Con `finished_at` da la duración, y permite comprobar que la corrida del lunes salió a las 05:00. |
| `finished_at` | `timestamptz` nulo | Cuándo terminó (o falló). Nulo + `status = running` antiguo = corrida abandonada. |
| `heartbeat_at` | `timestamptz` | Se actualiza al cambiar de fase. Detecta corridas muertas sin `on_failure` (§9). |
| `window_start` / `window_end` | `date` | Semanas ISO recalculadas. Permite saber qué filas del destino pudo cambiar cada corrida. |
| `events_extracted` | `integer` | Filas leídas de `telemetry_events`. Si cae a 0 con actividad real en dominio, la captura está rota. |
| `events_deduplicated` | `integer` | Filas descartadas por `eventId` u `order_id` repetidos. Un salto indica reintentos anómalos del cliente. |
| `events_rejected` | `integer` | Filas con oficina, moneda o programa inválidos. Deben ser 0; si no, hay un bug en la captura. |
| `rows_computed` | `integer` | Filas agregadas por la transformación. |
| `rows_upserted` | `integer` | Filas escritas en el destino (insertadas o actualizadas). Se compara con `rows_computed` para confirmar que la carga fue completa. |
| `rows_removed` | `integer` | Combinaciones obsoletas borradas en las semanas recalculadas (§7.3). |
| `source_max_timestamp` | `timestamptz` | El `timestamp` más reciente visto en la ventana: detecta silencio (no llegan eventos desde X). |
| `reconciliation` | `jsonb` | Por oficina y semana: órdenes reales en `inventory_asset_entries` y `inventory_asset_exits` frente a `inbound_order_created` y `outbound_order_created` recibidos tras deduplicar. Hoy mostrará la diferencia de los productos legados sin `programme_id` (§1.2). |
| `error_message` | `text` nulo | Mensaje del error que hizo fallar la corrida, saneado y sin la URL de conexión ni secretos. |
| `optional_steps` | `jsonb` nulo | **(Parte 2)** Estado de cada paso no crítico (`export_eval_snapshot`: `COMPLETED`/`FAILED` + mensaje). Un fallo opcional queda registrado sin marcar la corrida como fallida. |
| `error_details` | `jsonb` nulo | `eventId` de las filas rechazadas (máx. 50) y la task de Prefect que falló, para reproducir el problema sin abrir la base. |

## 11. Mapeo a Prefect

**(Parte 2) Organización del código:**
- Orquestación en **`data/pipelines/pipeline.py`**, el punto de entrada que pide el enunciado.
- Acceso a datos en `data/pipelines/reporting_store.py`.
- Funciones de la API en `data/pipelines/queries.py` y `data/pipelines/triggers.py`.
- Las transformaciones puras viven en `data/process/weekly_office_program_performance.py`.

### 11.1 Flows

| Flow | Firma | Qué hace |
|---|---|---|
| **`weekly_office_program_performance_flow`** (principal) | `(week_start: date \| None = None, lookback_weeks: int \| None = None, trigger: str = "manual", requested_by: str \| None = None, run_id: str \| None = None) -> dict` | Calcula la ventana (`scheduled`: la semana cerrada y la anterior; `manual`: la semana en curso y la anterior), o adopta la corrida que registró la API (`run_id`), y encadena las tasks de §11.2. Devuelve el resumen de la corrida, con su `run_id`. |
| `backfill_weekly_office_program_performance` (implementado en la Parte 2) | `(from_week: date, to_week: date)` | Llama al flow principal como subflow con todo el rango de semanas y `trigger = "backfill"`. Sirve tras corregir datos o al cargar el histórico por primera vez. |

**Deployment:** `weekly_office_program_performance_flow/scheduled`, con un cron `0 5 * * 1` (UTC). **(Parte 2)** Se crea con `python data/pipelines/pipeline.py --serve` (`flow.serve`). Un único worker de proceso fuera del contenedor de la API: el VPS tiene 957 MB y Pandas no debe cargarse en el proceso de la API.

**(Parte 3) Subflows.** El flow principal ya no contiene la lógica de las etapas: registra la corrida (`start_pipeline_run` / `finish_pipeline_run`) e invoca en secuencia un subflow (`@flow`) por etapa. Cada subflow recibe y devuelve valores explícitos, sin variables globales, y abre su propio engine (`reporting_engine()`), así que se puede ejecutar por separado.

| Subflow | Firma | Tasks que invoca |
|---|---|---|
| `extract_weekly_performance_sources` | `(window_start: date, window_end: date) -> {"raw", "domain_orders", "domain_error"}` | `extract_source_events`, `count_domain_orders` (con `return_state=True`) |
| `transform_weekly_office_program_kpis` | `(raw, window_start: date, window_end: date) -> {"rows", "stats"}` | `prepare_weekly_source_events` → `compute_total_material_cost`, `compute_kits_delivered_count`, `compute_shortage_events_count`, `compute_cost_variance_events_count` → `assemble_weekly_office_program_rows` |
| `load_weekly_office_program_performance` | `(rows, window_start: date, window_end: date, fault=None) -> {"rows_upserted", "rows_unchanged", "rows_removed"}` | `load_weekly_performance` |
| `export_weekly_performance_snapshot` (opcional) | `(rows, run_id: str, fault=None) -> str` | `export_eval_snapshot`. El flow principal lo invoca con `return_state=True`. |

### 11.2 Tasks

| Task | Etapa | Entrada → salida | Reintentos |
|---|---|---|---|
| `start_pipeline_run` | Control | Marca `failed` las corridas `running` abandonadas, inserta la fila `running` y devuelve `run_id` | 0 (si choca con otra `running` → el flow termina `Failed` con 409 lógico) |
| `extract_source_events` | **Extracción** | ventana → DataFrame crudo de `telemetry_events` (READ ONLY) | `retries=3`, `retry_delay_seconds=[10, 30, 90]` (pooler de Supabase) |
| `count_domain_orders` | Extracción (conciliación) | ventana → conteos por office y semana de `inventory_asset_entries` / `inventory_asset_exits` | `retries=3` |
| `prepare_weekly_source_events` | **Transformación** | DataFrame crudo → eventos válidos con `week_start` + métricas (`deduplicated`, `rejected`). Cubre aplanar, quedarse con los 4 tipos, deduplicar y validar (§6, pasos 1–5). **(Parte 3)** Sustituye a `transform_weekly_kpis`, con la misma caché. | 0 (es determinista: reintentar no cambia el resultado) |
| `compute_total_material_cost` · `compute_kits_delivered_count` · `compute_shortage_events_count` · `compute_cost_variance_events_count` | **Transformación** (Parte 3) | Eventos preparados → un KPI del BRIEFING §2 por office × programa × semana. Cada uno es una función de `data/process/` con su test unitario. | 0 |
| `assemble_weekly_office_program_rows` | **Transformación** (Parte 3) | Los 4 KPIs → una fila por office × programa × semana, con `currency` (§6, pasos 6–8) | 0 |
| `load_weekly_performance` | **Carga** | DataFrame agregado → `rows_upserted`, `rows_removed` (transacción única de §9) | `retries=2`, `retry_delay_seconds=60`. Es seguro porque la carga es idempotente. |
| `export_eval_snapshot` | **Opcional** (Parte 2) | Filas calculadas → JSON en `data/eval/output/`. Se invoca con `return_state=True`: si falla, el flow lo registra en `optional_steps` y continúa. | 0 |
| `finish_pipeline_run` | Control | Escribe `status = 'completed'`, contadores, `reconciliation`, `finished_at` | `retries=3` |

**(Parte 2) Implementación de la resiliencia:**
- **Fallos:** el flow envuelve las etapas en `try/except`. Cualquier excepción escribe `status = 'failed'`, `phase` y `error_message` en `pipeline_runs` y se vuelve a lanzar, así que el flow termina en `Failed`.
- **Conciliación:** `count_domain_orders` se invoca con `return_state=True`, y su fallo se maneja explícitamente con `reconciliation.status = 'unavailable'`.
- **SIGTERM (tarea 14):** `pipeline.py` convierte SIGTERM en `SystemExit` y el flow lo captura (`except BaseException`). Así, si el planificador o el script nocturno detienen el proceso, la corrida queda `failed` y no `running` hasta el timeout.
- **Reintento de `start_pipeline_run`:** usa `retry_condition_fn` para no reintentar cuando la causa es otra corrida en curso.
- **Caché de `prepare_weekly_source_events`** (antes `transform_weekly_kpis`; es el paso costoso de la transformación): usa `cache_key_fn`, cuya clave es la ventana + los `id` de `telemetry_events` extraídos + el código de la transformación, con `cache_expiration` = 1 h. Una nueva corrida en la hora siguiente con los mismos datos reutiliza el resultado; un evento nuevo o tardío cambia la clave.

### 11.3 States relevantes

| State de Prefect | Dónde aparece | Qué significa en este pipeline |
|---|---|---|
| `Scheduled` / `Pending` | Flow run del lunes antes de las 05:00 | Corrida en cola; aún no hay fila en `pipeline_runs`. |
| `Running` | Flow y tasks | `pipeline_runs.status = 'running'`; `phase` dice la etapa. |
| `Retrying` / `AwaitingRetry` | `extract_source_events`, `load_weekly_performance` | Fallo transitorio de Supabase. Gracias a la idempotencia, el reintento no duplica. |
| `Completed` | Flow | `pipeline_runs.status = 'completed'`; el dashboard muestra la semana. |
| `Failed` | Task agotó reintentos → flow | `on_failure` deja `status = 'failed'` con fase y error. El destino conserva la última versión buena. |
| `Crashed` | Worker muerto (OOM, reinicio) | No llega a correr `on_failure`. La siguiente corrida detecta el `heartbeat_at` vencido y la marca `failed`. |
| `Cancelled` | Cancelación manual desde la UI de Prefect | Igual que `Failed` a efectos de datos: la transacción de carga se revierte. |

### 11.4 Prefect blocks (configuración y credenciales)

| Block | Tipo | Contenido | Por qué un block |
|---|---|---|---|
| `nexova-supabase-reporting` | `Secret` (núcleo de Prefect) | URI del *transaction pooler* de Supabase **Nexova-test** (puerto 6543), la misma que `DATABASE_URL` de la API | La credencial no vive en el código ni en el repo; se rota en un solo lugar. **(Parte 2)** Se usa `Secret` en lugar de `SqlAlchemyConnector` para no añadir `prefect-sqlalchemy`. `reporting_engine()` lo carga con `Secret.load(...).get()`; si el block no existe (desarrollo), usa `REPORTING_DATABASE_URL` / `DATABASE_URL`. |
| `nexova_reporting_config` | **Variable** de Prefect (JSON) | `{"lookback_weeks": 2, "stale_run_minutes": 15}` | Parámetros de negocio editables sin redesplegar. **(Parte 2)** En Prefect 3 las Variables sustituyen al block `JSON`, que está en desuso. Si no existe, se usan los valores por defecto del código. La tabla oficina → moneda vive en `data/process/` (`OFFICE_CURRENCY`). |
| `nexova-reporting-alerts` (Parte 3) | `Secret` / webhook | Destino de la alerta "no hubo corrida `completed` el lunes antes de las 07:00 UTC" | Observabilidad sin credenciales en el código. |

La API **no** usa los blocks para leer el destino: `services/reporting/` lee con el engine que ya tiene (`DATABASE_URL`). Los blocks son para el worker de Prefect.

## 12. Integración con la aplicación: `services/reporting/`

Módulo **nuevo** `services/reporting/`, registrado en `services/api/app/main.py` como un router más. Está separado de `services/telemetry/` y de `GET /telemetry/report`.

- **Solo HTTP:** autenticación, validación de parámetros y forma de la respuesta. **Ninguna lógica de ETL**; todo se importa de `data/pipelines/`.
- **Acceso:** los tres endpoints exigen rol `manager` o `admin` (`ManagerOrAdminUser`), porque la audiencia es Laura y Elena.

| Endpoint | Para qué | Llama a (en `data/pipelines/`) | Respuesta |
|---|---|---|---|
| `GET /reporting/weekly-office-program-performance?week_start=YYYY-MM-DD` | **Consulta de KPIs**: el feed del dashboard de la Parte 3. `week_start` opcional; por defecto, la semana calculada más reciente. Debe ser lunes; si no, 422. | `queries.get_weekly_performance(engine, week_start: date \| None) -> WeeklyPerformance` (SELECT sobre `reporting.weekly_office_program_performance`) | 200 con el JSON del BRIEFING §6. `total_material_cost` va como número con 2 decimales. Si la semana no tiene filas: `entries: []` más `last_run_status` de la última corrida, para que el dashboard distinga "sin actividad" de "no calculado". |
| `GET /reporting/pipeline-runs/latest` | **Consulta de estado** de la última corrida | `queries.get_latest_run(engine, pipeline_name="weekly_office_program_performance") -> PipelineRun \| None` | 200 con `run_id`, `status`, `phase`, `trigger`, `started_at`, `finished_at`, `window_start`, `window_end`, `rows_upserted`, `events_rejected`, `error_message`. Si nunca corrió: 404. |
| `POST /reporting/pipeline-runs` | **Disparo manual** ("Correr ahora") | `triggers.trigger_manual_run(engine, requested_by: str, week_start: date \| None, lookback_weeks: int) -> str`. **(Parte 2)** Registra la corrida (`running`) y arranca `data/pipelines/pipeline.py --run-id …` como proceso aparte, con el intérprete de `PIPELINE_PYTHON`; devuelve sin esperar. Mientras no haya servidor de Prefect ni deployment, esto sustituye a `run_deployment`. Si no hay intérprete con Prefect → **503**, sin dejar fila. | **202** con `{"run_id": …, "status": "running"}`. **409** si ya hay una corrida `running` (índice parcial de §9). `requested_by` = `user_uuid` del token. |

Resultado:
- La API nunca importa Pandas para este pipeline: solo lee tablas ya calculadas.
- El cálculo pesado corre en el worker de Prefect.
- Importar en la dirección `services/ → data/pipelines/`, y nunca al revés, cumple la regla del enunciado.

**Ejemplo de respuesta de KPIs** (forma exacta del BRIEFING §6; valores ilustrativos):

```json
{
  "week_start": "2026-12-14",
  "entries": [
    { "office": "valencia", "programme_id": "liderazgo-basico", "total_material_cost": 62.50,
      "kits_delivered_count": 1, "shortage_events_count": 1, "cost_variance_events_count": 0, "currency": "EUR" },
    { "office": "miami", "programme_id": "ventas-b2b", "total_material_cost": 1240.50,
      "kits_delivered_count": 18, "shortage_events_count": 1, "cost_variance_events_count": 0, "currency": "USD" }
  ]
}
```

EUR y USD aparecen lado a lado, nunca sumados (BRIEFING §7).

## 13. Respuestas a las preguntas guía

| # | Pregunta | Respuesta en este diseño |
|---|---|---|
| 1 | Duplicados en el origen | Dos capas en la transformación: primero `_envelope.eventId`, después la clave de negocio (`order_id`, o `trigger_order_id` + `product_id`) (§6, §7.1). La fuente no se toca porque es inmutable. |
| 2 | Reintento tras fallo en la carga | Carga en una transacción: o entran todas las filas o ninguna. La siguiente corrida recalcula y hace upsert sobre el `unique` (§9, tabla paso a paso). |
| 3 | Eventos tardíos | Ventana por `timestamp` del hecho y recálculo de semanas completas (`lookback_weeks = 2`, o backfill). `computed_at` y `pipeline_runs.window_*` dejan rastro de qué corrida cambió la semana (§7.2). |
| 4 | Silencio frente a ausencia | `status` + `source_max_timestamp` + `events_extracted` + `reconciliation`. Una semana sin filas con corrida `completed` y conciliación en 0 = sin actividad. Sin corrida `completed` = no calculado (alerta el lunes 07:00 UTC). |
| 5 | Trazabilidad evento → reporte | `run_id` (también tag del flow run) + `window_*` en `pipeline_runs`. Los `eventId` y `requestId` del `_envelope` permiten volver de una fila rechazada a la petición original. |
| 6 | Crecimiento frente a pérdida | La conciliación compara los eventos con las órdenes reales de `inventory_asset_entries` y `inventory_asset_exits` por oficina y semana. Si el negocio crece, crecen ambos; si se pierde captura, crece la diferencia. |
| 7 | Caída de la base a mitad | Checkpoint `phase` en `pipeline_runs`. Los datos se revierten solos (transacción), y extracción y transformación se repiten porque son baratas y deterministas (§9). |
| 8 | Buffer offline en el navegador | Ya existe una cola en memoria con reintentos y `sendBeacon`. El riesgo es duplicar o retrasar; lo asume el servidor y este pipeline: deduplicación (§7.1) y recálculo de ventana (§7.2). No se añade `localStorage` en la v1. |
| 9 | Reintentos de `POST /telemetry/events` | Hoy el endpoint inserta siempre, sin `Idempotency-Key`. El pipeline lo tolera deduplicando. La mejora (índice único parcial por `eventId` + 200 si ya existe) se anota como trabajo de la ruta de telemetría (§7.1). |
| 10 | Corridas concurrentes | Índice único parcial `status = 'running'` → 409 al disparo manual, más `pg_advisory_xact_lock` en la carga, más un `run_id` único por corrida (§9). |

## 14. Fuera de alcance de la v1

- Conversión de moneda (BRIEFING §4: v2, cuando haya fuente de tipo de cambio).
- Cualquier evento fuera de los 4 de §1.1 (p. ej. `direct_stock_edit_rejected`): el BRIEFING lo prohíbe para la v1.
- Modificar `services/telemetry/analysis.py`, `GET /telemetry/report` o escribir en `telemetry_events`.
- Asignar `programme_id` a los 15 productos legados: es un dato de negocio que decide Elena, no el pipeline. Hasta entonces la conciliación muestra la diferencia.
- Índice único por `eventId` en `telemetry_events` (propuesta para una migración propia de la ruta de telemetría).
- Dashboard y subflows: hechos en la Parte 3 (§16).

## 15. Ejecución y frecuencia (Parte 2)

**Frecuencia del ciclo de reporting:** semanal. La corrida programada es el **lunes a las 05:00 UTC** (cron `0 5 * * 1`): 06:00 en Valencia y 00:00 en Miami en invierno. Recalcula la semana ISO cerrada y la anterior, para absorber eventos tardíos. Las corridas manuales (`POST /reporting/pipeline-runs` o la CLI) recalculan por defecto la semana en curso y la anterior.

**Comandos de ejecución** (desde la raíz del repo; `REPORTING_DATABASE_URL` o `DATABASE_URL` apuntando a PostgreSQL con las migraciones `0003` y `0005` aplicadas):

```bash
python data/pipelines/pipeline.py                                    # corrida manual: semana en curso + anterior
python data/pipelines/pipeline.py --trigger scheduled                # la corrida del lunes
python data/pipelines/pipeline.py --week-start 2026-12-07 --lookback-weeks 1
python data/pipelines/pipeline.py --backfill-from 2026-11-02 --backfill-to 2026-12-07
python data/pipelines/pipeline.py --serve                            # proceso que sirve el cron "0 5 * * 1"
```

**Entorno del pipeline (aparte del de la API).** Prefect no entra en `services/api/pyproject.toml`, `uv.lock` ni en la imagen de la API. El pipeline tiene sus propias dependencias fijadas en `data/pipelines/requirements.txt` (Prefect, Pandas, SQLAlchemy, psycopg):

```bash
uv venv data/pipelines/.venv --python 3.11
uv pip install --python data/pipelines/.venv/bin/python -r data/pipelines/requirements.txt
data/pipelines/.venv/bin/python data/pipelines/pipeline.py           # = python data/pipelines/pipeline.py en ese entorno
```

La API dispara las corridas manuales con ese intérprete: `PIPELINE_PYTHON=<repo>/data/pipelines/.venv/bin/python` (y `PIPELINE_LOG_DIR` para el log de cada corrida). Sin `PIPELINE_PYTHON`, `POST /reporting/pipeline-runs` responde **503**. La imagen de producción de la API (`deploy/Dockerfile.api`) no copia `services/reporting/` ni `data/`, así que allí los endpoints de reporting no se registran. Su despliegue en el VPS es una decisión posterior.

- **Códigos de salida:** `0` completada · `1` fallida (la fila de `pipeline_runs` dice `failed`, la fase y el error) · `2` ya hay otra corrida en curso.
- **Prueba de fallos** (solo para pruebas; nunca se define en producción):
  - `PIPELINE_FAULT_INJECTION=load_after_upsert` falla la carga después del upsert y antes del COMMIT;
  - `PIPELINE_FAULT_INJECTION=snapshot` falla el paso opcional.

## 16. Subflows, tests y dashboard (Parte 3)

**Subflows.** Ver §11.1. El CLI de la Parte 2 no cambia: `python data/pipelines/pipeline.py` y sus opciones (§15) siguen siendo válidos. Tras el refactor, una corrida sobre los mismos datos deja el destino con la misma huella md5 (`docs/evidence/ai-eng-milestone-data-pipeline-enhancement/`).

**Tests unitarios** (`tests/pipelines/`, en el entorno del pipeline):

```bash
uv pip install --python data/pipelines/.venv/bin/python -r data/pipelines/requirements-dev.txt
data/pipelines/.venv/bin/python -m pytest tests/pipelines/test_pipeline.py   # = python -m pytest tests/pipelines/test_pipeline.py
```

- `test_pipeline.py`: llama a cada task de transformación con `.fn`, sin servidor de Prefect, base de datos ni API. Usa filas de `telemetry_events` en memoria con la forma del BRIEFING (`properties` + `_envelope`).
  - Cubre los 4 KPIs, uno calculado a mano: 40 × 12,50 € + 10 × 8,75 € = 587,50 €.
  - Incluye entradas inválidas: `programme_id` nulo, costo de texto o negativo, moneda de la otra oficina, `tags` nulo, y una task que recibe datos sin preparar.
- `test_subflows.py`: ejecuta `transform_weekly_office_program_kpis` por separado, con un servidor de Prefect temporal (`prefect_test_harness`).

**Dashboard** (`uis/backoffice/inventory/src/views/reporting.ts`, ruta `/backoffice/inventory/reporting`, enlace «Reporte semanal»):
- Lo consume `GET /reporting/weekly-office-program-performance` y, para la fecha de actualización, `GET /reporting/pipeline-runs/latest`.
- Una tabla por KPI con el nombre exacto del BRIEFING y su «Qué mide».
- El periodo aparece como «Semana del lunes … al domingo …», con navegación entre semanas.
- Cada oficina va en su moneda y con su propio total; nunca se suman EUR y USD.
- Un aviso indica si hay pedidos de inventario de la semana que no están en las cifras, según la conciliación de la corrida.
- Para Laura y Elena (rol manager o admin); con otro rol, un mensaje claro.
- Va bajo `/backoffice/inventory/` porque esas rutas ya las sirven `serve.cjs` y el nginx de producción. Así no hace falta tocar la configuración de despliegue. La imagen de producción de la API aún no incluye `services/reporting/` (decisión de la Parte 2).

**Mejoras adicionales de las preguntas de diseño:** ninguna nueva en esta parte. Lo que señaló §13 ya está implementado desde la Parte 2:
- el bloqueo de concurrencia (índice parcial `ux_pipeline_runs_one_running` + `pg_advisory_xact_lock`);
- el `heartbeat_at`, con la marca de corridas abandonadas;
- la conciliación con las tablas de dominio.

La alerta de silencio (avisar si el lunes no hay corrida `completed`) necesita un canal de notificación que el proyecto aún no tiene. Queda para la tarea de procesos en segundo plano.
