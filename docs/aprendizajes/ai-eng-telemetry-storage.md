# Almacenamiento de telemetría

- **Qué pedía el reto:**
  - Crear en Supabase la tabla `telemetry_events`: 8 columnas, 3 índices y sin UPDATE ni DELETE.
  - Sustituir el stub `POST /telemetry/events` por un endpoint real que valide **evento a evento** con el mismo `TelemetryEvent` y guarde los válidos con **un solo bulk insert**. Debe responder `{received, stored, rejected}`.
  - El frontend no debe cambiar ni una línea.

- **Qué se hizo y decisiones clave:**
  - `infra/migrations/0003_telemetry_events.sql`:
    - Crea la tabla con checks (`service`, `level`, `event_type` en formato `entidad_acción`, `tags` como objeto) y sus índices: btree en `timestamp`, btree en `event_type` y GIN en `tags`.
    - Añade triggers que rechazan `UPDATE`, `DELETE` y `TRUNCATE`.
    - Activa RLS sin políticas y retira permisos a `anon` y `authenticated`. Así la API REST pública de Supabase no ve la tabla y la API escribe como propietaria.
  - La tabla se declara en una `MetaData` propia (`app/telemetry/storage.py`), no en `SQLModel.metadata`. El `create_all` del arranque nunca crea una copia sin triggers ni RLS.
  - `app/telemetry/router.py`:
    - El cuerpo es `{"events": list[Any]}` y se recorre en un bucle.
    - Cada elemento pasa por `TelemetryEvent.model_validate` y por `contract_errors`, que lo compara con el esquema de su propio `event_type`: allowlist, tipos, enums, oficina → moneda, `source`, ids no nulos.
    - Un fallo suma a `rejected` y el bucle sigue. Si falla la base de datos responde 503, para que el `TelemetryService` reintente.
  - `app/telemetry/contract.py` es un validador draft-07 mínimo para las 20 palabras clave que usa el esquema. Así no se añade `jsonschema` al lockfile, que es una ruta protegida. Un test falla si el esquema empieza a usar otra palabra clave, y los 34 ejemplos del esquema validan.
  - Mapeo envelope → fila:
    - `service` = `backoffice` para `backoffice_web`.
    - `level` sale de una tabla: errores técnicos → `error`; rechazos y alertas → `warn`.
    - `value` es la cifra principal de cada evento.
    - `message` es un resumen hecho solo con claves del allowlist.
    - `tags` = `properties` + `_envelope`.

    Está documentado en la §13 del plan, y un test compara esa tabla con el código.
  - En Supabase (proyecto **Nexova-test**, con autorización de Francisco) se aplicaron 0002 (campos de inventario) y 0003, cada una en una sola transacción y dos veces cada una para comprobar la idempotencia. Antes y después se inspeccionó en modo solo lectura.

- **Conceptos clave:**
  - *Validación parcial:* con `events: list[TelemetryEvent]` en la firma, un evento malo convierte todo el lote en un 422. Con `model_validate` en un bucle se guardan los buenos. Ejemplo: el lote de curl dio `{"received":6,"stored":2,"rejected":4}`.
  - *Contrato = envelope + esquema por evento:* Pydantic no sabe que en `order_form_started` el `userId` es obligatorio; el esquema sí. Por eso el curl rechazó un evento que yo creía válido.
  - *Bulk insert:* `insert(table).values(rows)` genera un único `INSERT … VALUES (…), (…)`. El test cuenta las sentencias que llegan al cursor.
  - *Tabla append-only:* se impone con un trigger en la base de datos, no con «no escribir código de UPDATE». El test local ejecuta `UPDATE`, `DELETE` y `TRUNCATE` y espera la excepción.
  - *RLS en Supabase:* todo lo que está en `public` lo publica PostgREST. RLS sin políticas lo cierra a los roles públicos.
- **Comandos que conviene recordar:**
  - `cd services/api && env -u VIRTUAL_ENV uv run pytest -q --ignore=tests/test_inventory_postgres.py --ignore=tests/test_resend_live.py`
  - `TELEMETRY_PG_LOCAL_URL=postgresql+psycopg2://…@127.0.0.1:55432/<db> uv run pytest tests/test_telemetry_postgres_local.py` (solo Postgres local)
  - `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -1 -f infra/migrations/0003_telemetry_events.sql`
  - `E2E_WEB=http://127.0.0.1:5566 E2E_OUT=<dir> node scripts/e2e/telemetry-storage-e2e.mjs`
  - Consulta útil: `SELECT event_type, count(*) FROM telemetry_events WHERE tags @> '{"office":"valencia"}' GROUP BY 1;`
- **Errores que aparecieron y cómo se resolvieron:**
  - `exec_driver_sql` pasa un dict vacío de parámetros, y psycopg2 interpretó el `%` de `RAISE EXCEPTION '… %'` como un marcador. La transacción se revirtió entera. Se aplicó con el cursor DBAPI sin parámetros.
  - El primer E2E envió el formulario antes de que cargara el desplegable de activos: `form_validation_failed`, que también quedó guardado. Ahora espera a que `#asset_id` tenga el producto.
  - Los productos que ya existían en Supabase tienen `programme_id = NULL`, porque la 0002 no inventa valores. El frontend no emite `inbound_order_created` sin programa, así que el E2E crea un producto de prueba (`TEL09-…`) con programa.
  - El script E2E se movió de `uis/` a `scripts/e2e/`, para que el frontend tenga literalmente cero cambios.
- **Dónde aplicarlo en el futuro:** el informe de la tarea 10 consulta esta tabla: los índices `timestamp` y `event_type` sirven para los rangos y filtros, y el GIN sobre `tags` para las dimensiones del BRIEFING. El patrón «validar por elemento y aceptar parcialmente» sirve para cualquier ingesta por lotes (webhooks, importaciones CSV).
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| `telemetry_events` en Supabase con 8 columnas, 3 índices, sin UPDATE/DELETE | `docs/evidence/ai-eng-telemetry-storage/supabase-schema-verification.txt`; test local de inmutabilidad |
| Bulk insert y respuesta `{received, stored, rejected}` | `tests/test_telemetry_storage.py` (1 INSERT por lote); `mixed-batch-response.txt` |
| Rechazo individual sin cancelar el lote (`model_validate` por evento) | 12 casos parametrizados en `test_telemetry_storage.py`; lote curl 6/2/4 |
| `TelemetryEvent` sin modificar | `unchanged-frontend-and-model.txt` (`git diff main` vacío) |
| El frontend no cambió | Mismo fichero; el E2E usa el backoffice tal cual |
| Eventos técnicos y de negocio en la tabla con `event_type`, `timestamp` y `tags` | `supabase-telemetry-events-rows.png` / `.json` (20 filas) |
| `tags` preserva allowlists y dimensiones del BRIEFING | Test `tags == properties`; §13 del plan; filas con `office`, `programme_id`, `currency` |
| Una sola operación de insert por lote | Test que cuenta sentencias (SQLite y Postgres local) |
