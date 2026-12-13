# Captura de telemetría en el frontend

- **Qué pedía el reto:** el reto tiene tres fases.
  - Un endpoint stub `POST /telemetry/events` en FastAPI, que responde `{ "received": N }`.
  - Un `TelemetryService` en el backoffice: cola, batch de 10 s o 20 eventos, `sendBeacon` y reintentos con backoff. Tiene una única función `track()`.
  - Instrumentar las 5 métricas obligatorias del BRIEFING, más un piso técnico: errores, rendimiento y vistas de página.

  Todo debe usar los nombres y allowlists del plan de la 07, sin PII, y verificarse en la pestaña Network.

- **Qué se hizo y decisiones clave:**
  - **Stub** (`services/api/app/telemetry/`):
    - `models.py` define `TelemetryEvent`, con el envelope completo y `extra="forbid"`. Los UUID se validan y `userId` es `UUID | None`. `TelemetryBatch` admite de 1 a 100 eventos.
    - `router.py` registra en log `[telemetry] received N events: tipos` y devuelve `{"received": N}`. No pide autenticación: `sendBeacon` no puede enviar cabeceras.
    - `config.py` lee `TELEMETRY_ENDPOINT`.
  - **La API detecta y el backoffice emite.** La decisión de Francisco fue que todo pase por `track()`. Por eso la API no emite eventos: devuelve la condición en la respuesta (`services/api/app/routes/inventory.py`).
    - `cost_variance` en la respuesta de una entrada: compara con la mediana de las 5 órdenes anteriores del mismo producto, proveedor y oficina, con un mínimo de 3. El umbral es 10 %, configurable con `INVENTORY_COST_VARIANCE_THRESHOLD_PCT`.
    - `threshold_crossed` en la respuesta de una salida: es cierto cuando `stock_before > min_stock >= stock_after`.
    - `PUT/PATCH /inventory/products/{id}` devuelve 405 con `code: direct_stock_edit_rejected`. Para provocarlo desde la interfaz se creó el botón «✎ Ajustar stock» en la lista de activos.
  - **Campos que pedía el BRIEFING:** `programme_id`, `min_stock`, `supplier_id`, `unit_cost_minor`, `recipient_type` y las categorías `training_kit`, `certification` y `onboarding_equipment`.
    - Migración idempotente `infra/migrations/0002_inventory_telemetry_fields.sql`. Mapea las categorías antiguas: hardware, periféricos y material de oficina → `onboarding_equipment`; material de formación → `training_kit`.
    - Seed reproducible `scripts/seed_telemetry_briefing.py`: 7 productos, 3 programas, 14 entradas y 14 salidas entre Valencia (EUR) y Miami (USD). Produce 2 umbrales cruzados y 1 desviación de coste. Pasa por las rutas reales y se niega a usar un host que no sea local.
  - **TelemetryService** (`uis/backoffice/inventory/src/services/telemetry.ts`):
    - Cola en memoria, con flush a los 10 s o a los 20 eventos.
    - Reintentos 1 s → 2 s → 4 s ante errores de red, 5xx o 429; un 4xx se descarta sin reintentar.
    - `sendBeacon` en `visibilitychange` (pestaña oculta) y en `pagehide`.
    - Rellena el envelope: `eventId`, `requestId`, `sessionId` (en `sessionStorage`, nuevo al hacer login), `userId`, `timestamp`, `schemaVersion`, `source`, `environment` y `appVersion`.
    - Antes de encolar, comprueba el allowlist (`telemetry-catalog.ts`). Rechaza tipos desconocidos, claves extra, claves que faltan, `null` donde no se permite y cualquier valor con forma de email.
  - **Instrumentación** (`src/services/instrumentation.ts` y las vistas): el embudo de formularios, las validaciones fallidas, los rechazos de la API, `page_viewed`, `page_load_measured`, `frontend_error_captured` (huella FNV-1a, sin el texto del error), `api_request_failed`, `view_chunk_load_failed`, `session_expired` y `session_ended`.
  - **`userId`** es el `user_uuid` interno que devuelve `GET /auth/me`. No es PII. Se quitó el HMAC del plan de la 07 y el validador ya lo comprueba.
- **Conceptos clave:**
  - *Detectar ≠ emitir:* la API sabe si una salida cruza el mínimo; el frontend solo lo cuenta. Ejemplo: `trackOutboundCreated()` emite `stock_threshold_triggered` solo si `exit.threshold_crossed`.
  - *El allowlist vive en un solo sitio:* `event-schemas.json` → `telemetry-catalog.ts`. `tests/telemetry-catalog.test.ts` falla si los dos divergen.
  - *`sendBeacon` no admite cabeceras:* por eso el stub es anónimo y la autenticación se basa en el `userId` del envelope. En la Fase 3, la validación real será lo que proteja el endpoint.
  - *`crypto.subtle` solo funciona en contextos seguros (HTTPS):* producción va por HTTP, así que la huella de errores usa FNV-1a de 64 bits.
  - *Validar contra el esquema en los tests:* `tests/telemetry-instrumentation.test.ts` valida cada evento emitido con ajv contra `event-schemas.json`.
- **Comandos que conviene recordar:**
  - `cd services/api && env -u VIRTUAL_ENV uv run pytest -q --ignore=tests/test_inventory_postgres.py --ignore=tests/test_resend_live.py`
  - `cd uis/backoffice/inventory && npm test && npm run lint && npm run typecheck && npm run build`
  - `python3 docs/telemetry/build_telemetry_docs.py` (regenera el plan y los esquemas desde una sola fuente)
  - `SUPPLIER_DB_PATH=... DATABASE_URL=<postgres local> python scripts/seed_telemetry_briefing.py --reset`
  - `E2E_WEB=http://127.0.0.1:5566 E2E_OUT=<dir> node e2e/telemetry-e2e.mjs` (captura de red vía CDP)
- **Errores que aparecieron y cómo se resolvieron:**
  - El trabajo empezó por error en `main`. Se creó la rama conservando los cambios sin commitear.
  - El seed falló porque `EmailStr` rechaza el dominio `.test`. Se cambió a `example.com`.
  - Un test hacía `[...].map(stockLevel)` y `map` pasaba el índice como umbral. Se corrigió con `n => stockLevel(n)`.
  - El `Blob` de jsdom no tiene `.text()`. El mock de `sendBeacon` lee el cuerpo con `FileReader`.
  - zsh no separa en palabras una variable que contiene un comando. Para `docker exec … psql` se usó una función de shell.
- **Dónde aplicarlo en el futuro:** en la Fase 3 (task 09), el stub se sustituye por validación con el mismo `TelemetryEvent` más persistencia en Supabase. Lo mismo aplica a cualquier frontend que necesite telemetría sin una SDK de terceros.
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| Stub `POST /telemetry/events` acepta `TelemetryEvent[]` y devuelve `{received: N}` | `services/api/tests/test_telemetry_stub.py`; `docs/evidence/ai-eng-telemetry-capture/api-telemetry-stub.log` |
| `TelemetryEvent` refleja el envelope completo | `services/api/app/telemetry/models.py`; tests de envelopes malformados → 422 |
| URL desde `NEXT_PUBLIC_TELEMETRY_ENDPOINT` | `src/main.ts`, `serve.cjs`, `deploy/nginx/nexova.conf`, `.env.example` |
| `TELEMETRY_ENDPOINT` en la config del backend | `app/telemetry/config.py`, `services/api/.env.example`, `deploy/env.production.example` |
| Cola, batch 10 s/20, `sendBeacon`, backoff | `tests/telemetry.test.ts` (11 tests) |
| Envelope automático; `track()` solo recibe tipo y propiedades | `tests/telemetry.test.ts`, primer test |
| Sin `fetch` de telemetría fuera del servicio | `tests/telemetry-instrumentation.test.ts`, último test |
| 5 métricas obligatorias instrumentadas | `tests/telemetry-instrumentation.test.ts`; `network-capture.json` (E2E) |
| Piso técnico (errores, rendimiento, navegación) | `frontend_error_captured`, `page_load_measured`, `api_request_failed`, `page_viewed` (tests y E2E) |
| Nombres y allowlists del plan | `tests/telemetry-catalog.test.ts`; validación ajv de cada evento emitido |
| Sin PII | Guardia de emails en `rejectReason`; test de PII; `userId` es un UUID interno |
| DevTools Network: lote con respuesta 200 | `docs/evidence/ai-eng-telemetry-capture/devtools-network-telemetry-events.png` |
