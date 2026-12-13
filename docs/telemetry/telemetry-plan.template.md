# Plan de telemetría — Nexova (sistema de inventario y backoffice)

> Responde al RFI del equipo de gestión: qué datos capturar del sistema de inventario y del resto del backoffice, con qué estructura y con qué urgencia. Es un documento de diseño: **no instrumenta nada todavía**. La instrumentación es la siguiente tarea (captura de eventos).
>
> Entregables: este plan y [`event-schemas.json`](./event-schemas.json) (JSON Schema draft-07). Las fichas de eventos, el catálogo y los esquemas se generan desde una única especificación con [`build_telemetry_docs.py`](./build_telemetry_docs.py) (la narrativa vive en `telemetry-plan.template.md`), y [`check_event_schemas.py`](./check_event_schemas.py) comprueba que coinciden.

## 0. Resumen

| Dato | Valor |
|---|---|
| Eventos diseñados | **{{TOTAL}}** |
| Obligatorios (BRIEFING §3) | **{{MANDATORY}}**: `inbound_order_created`, `outbound_order_created`, `stock_threshold_triggered`, `direct_stock_edit_rejected`, `kit_cost_variance_detected` |
| Oportunidades identificadas | **{{IDENTIFIED}}** |
| Categorías | negocio (inventario, proveedores, incidencias), autenticación y seguridad, rendimiento, errores, navegación |
| Versión de esquema | `1.0.0` |

Cada evento tiene: frase de justificación (hipótesis → decisión), clasificación, punto exacto de instrumentación, allowlist cerrado de `properties`, tipos, obligatoriedad, tratamiento de PII y decisión stream/batch justificada.

## 1. Fuentes y alcance

- **Autoridad de negocio:** el BRIEFING de telemetría de Nexova (Valencia + Miami), §2 entidades, §3 métricas obligatorias, §6 restricciones. Las métricas obligatorias, sus nombres y los campos mínimos (`office`, `product_id`, `product_category`, `programme_id`, `quantity`, `currency`) se copian **literalmente**.
- **Estado real de la aplicación:** `main` en `6932e7f` (API FastAPI en `services/api/`, backoffice en `uis/backoffice/`). Los puntos de instrumentación citan ficheros y rutas que existen hoy.
- **Hechos vs. prerrequisitos:** cuando el BRIEFING pide un dato que la aplicación aún no guarda (programa, costo unitario, categorías del BRIEFING, umbral en servidor), el esquema lo exige igualmente y la sección 11 lo lista como prerrequisito de la instrumentación. **No se inventan valores** para rellenarlo.

## 2. Métricas obligatorias del BRIEFING

| `event_type` (BRIEFING) | Se dispara cuando… | Hipótesis | Decisión | Entrega |
|---|---|---|---|---|
| `inbound_order_created` | Llega un lote nuevo de material desde un proveedor | Cuánto material se produce/compra, para qué programa y con qué costo | Planificar la producción según la demanda esperada de matrículas (Elena) | batch |
| `outbound_order_created` | Se entrega un kit o certificado a un cliente, candidato, consultor o agente | Qué programas consumen más material y a qué ritmo | Anticipar la reposición antes de una ola de matrículas (Elena) | batch |
| `stock_threshold_triggered` | El stock de un ítem cae por debajo del mínimo configurado | Con qué frecuencia un programa se queda sin material | Ajustar el mínimo o acelerar la reimpresión (Elena) | stream |
| `direct_stock_edit_rejected` | Un usuario intenta modificar el stock fuera de una orden y el sistema lo rechaza | Si el personal intenta saltarse la trazabilidad | Reforzar capacitación o permisos en la oficina con más intentos (Patricia) | stream |
| `kit_cost_variance_detected` | El costo unitario de una entrada varía más del umbral (10 %) respecto al histórico del mismo material/proveedor | Cuándo un proveedor sube precios de forma anómala | Alertar a Elena y Laura para renegociar o cambiar de proveedor | stream |

Los cinco llevan **siempre** los seis campos mínimos del BRIEFING con estos valores exactos:

| Campo | Valores permitidos |
|---|---|
| `office` | `valencia`, `miami` |
| `product_id` | id del producto |
| `product_category` | `training_kit`, `certification`, `onboarding_equipment` |
| `programme_id` | slug del programa, p. ej. `ventas-b2b`, `liderazgo-basico` |
| `quantity` | unidades de la orden |
| `currency` | `EUR` (Valencia) o `USD` (Miami), sin conversión |

Todos están diseñados para agregarse por `office` y `programme_id`, que son las dimensiones del futuro dashboard de L&D (Elena) y del reporte semanal (Laura).

## 3. Flujo de gestión de inventario y puntos de instrumentación

Recorrido de un operador autenticado, desde que entra hasta que completa una orden. Cada paso indica qué evento se emite y dónde.

| Paso | Qué ocurre | Punto de instrumentación | Evento(s) |
|---|---|---|---|
| 1. Acceso | `POST /auth/login` | `routes/authentication.py` → `login` | `user_login_succeeded` / `user_login_failed` |
| 2. Navegación | Abre Productos, Entradas, Salidas o Historial | `inventory/src/app.ts` (render de la ruta) | `page_viewed`, `page_load_measured`, `view_chunk_load_failed` |
| 3. Empieza una orden | Primer campo tocado en el formulario | `views/inbound.ts`, `views/outbound.ts` | `order_form_started` |
| 4. Validación en el navegador | El formulario bloquea el envío | `submit` de la vista | `form_validation_failed` |
| 5a. Orden de entrada aceptada | `POST /inventory/orders/inbound` → 201 (la respuesta trae `cost_variance`) | `views/inbound.ts`, `track()` tras el 201 | **`inbound_order_created`**, **`kit_cost_variance_detected`** (si `cost_variance` no es `null`) |
| 5b. Orden de entrada rechazada | 404 / 422 | `views/inbound.ts`, `catch` del envío | `inbound_order_rejected` |
| 6a. Orden de salida aceptada | `POST /inventory/orders/outbound` → 201 (la respuesta trae `threshold_crossed`) | `views/outbound.ts`, `track()` tras el 201 | **`outbound_order_created`**, **`stock_threshold_triggered`** (si `threshold_crossed`) |
| 6b. Orden de salida rechazada | 400 stock insuficiente / 404 / 422 | `views/outbound.ts`, `catch` del envío | `outbound_order_rejected` |
| 7. Intento de editar el stock directamente | Acción «Ajustar stock» en Activos → `PATCH /inventory/products/{asset_id}` → 405 `direct_stock_edit_rejected` | `views/products.ts`, `track()` al recibir el 405 | **`direct_stock_edit_rejected`** |
| 8. Interrupciones | Token caducado o abandono | `app.ts` (`onUnauthorized`), `pagehide` | `session_expired`, `order_form_abandoned` |
| Transversal | Latencia, 5xx y errores de JS | `main.py` (`timing_middleware`, handler 500), `lib/http.ts`, listener global | `api_latency_recorded`, `server_error_raised`, `api_request_failed`, `frontend_error_captured` |

Puntos del flujo de inventario: **11** (pasos 2–8), por encima del mínimo de 5. Incluyen los tres casos que pide el enunciado: intento directo de modificar stock (paso 7), validaciones fallidas (pasos 4, 5b y 6b) y activación del umbral mínimo (paso 6a).

**Quién detecta y quién emite.** La API es la que **detecta** las condiciones de negocio, porque es la única que conoce el histórico de costes y el stock real: devuelve `cost_variance` en la entrada, `threshold_crossed` en la salida y un 405 con `code: direct_stock_edit_rejected` ante una edición directa. El backoffice **emite** todos los eventos con `track()` del `TelemetryService` (`uis/backoffice/inventory/src/services/telemetry.ts`), en este orden: `*_order_created` → `kit_cost_variance_detected` / `stock_threshold_triggered`. Ningún componente llama a `fetch` para telemetría.

## 4. Catálogo completo

Cada fila completa la frase obligatoria. Si un evento no la completaba, se descartó (sección 12).

<!-- GENERATED:CATALOG -->

## 5. Event Envelope

Todo evento, de cualquier fuente, es un objeto JSON con **exactamente** estas claves de primer nivel. No se permiten otras (`additionalProperties: false`).

| Campo | Tipo | Regla de generación |
|---|---|---|
| `eventId` | string (UUID v4) | Lo genera el emisor al crear el evento. Clave de deduplicación en la ingesta. |
| `timestamp` | string ISO 8601 UTC (`2026-12-12T10:15:30.123Z`) | Momento del hecho, no el de envío: el `TelemetryService` lo fija con `new Date().toISOString()` al llamar a `track()`. |
| `sessionId` | string (UUID v4) o `null` | Lo genera el `TelemetryService`: uno anónimo al cargar (para los eventos antes del login) y uno nuevo cuando aparece un usuario distinto, es decir, al iniciar sesión. Se guarda en `sessionStorage` (`nexova.telemetry.session`) junto al usuario y la hora de inicio. Solo es `null` en eventos agregados de servidor. |
| `userId` | string (UUID v4) o `null` | **Id interno** de la cuenta (`user_uuid`, el mismo que ya firma cada orden de inventario), que `GET /auth/me` devuelve a la sesión. No es un dato personal: nunca email, nombre ni contraseña. `null` antes del login. |
| `event_type` | string `entidad_acción` (`^[a-z]+(_[a-z]+)+$`) | Constante por esquema. |
| `schemaVersion` | string SemVer | Versión del esquema del evento (`1.0.0` hoy). |
| `requestId` | string (UUID v4) | Correlación. Hoy el `TelemetryService` genera uno por evento. La fase de almacenamiento añadirá la cabecera `X-Request-Id` en la API para unir evento, petición y la línea `[timing]` del log. En los agregados de servidor identifica el volcado. |
| `source` | `api` \| `backoffice_web` \| `job` | Emisor; constante por esquema. |
| `environment` | `production` \| `staging` \| `development` \| `test` | Configuración del despliegue. |
| `appVersion` | string | SHA corto del commit desplegado. Sirve para atribuir errores a una versión. |
| `properties` | object | Payload propio del evento, cerrado por su allowlist. |

**Taxonomía de `event_type`.** Las entidades son sustantivos del dominio: `inbound_order`, `outbound_order`, `stock_threshold`, `product`, `user_login`, `session`, `password_reset`, `supplier`, `incident`, `page`, `api_latency`… Las acciones son verbos en participio pasado, con vocabulario cerrado:

| Verbo | Uso |
|---|---|
| `created` | alta confirmada |
| `rejected` | la API rechaza una operación de negocio |
| `triggered` / `detected` | reglas automáticas (umbral / anomalía) |
| `changed` | cambio de un valor o estado |
| `started` / `abandoned` | embudos |
| `succeeded` / `failed` | resultados binarios con urgencia distinta |
| `attempted` | operación con varios resultados en `properties.outcome` |
| `requested`, `expired`, `ended` | ciclo de vida de sesión y cuenta |
| `viewed`, `measured`, `recorded`, `captured`, `raised`, `reported`, `completed` | observación técnica |

Ejemplo completo (`outbound_order_created`):

```json
{
  "eventId": "0d8b7c55-1f0e-4a1b-a6d2-3f9e8c7b6a51",
  "timestamp": "2026-12-12T10:15:30.123Z",
  "sessionId": "8a4f2e10-6c3b-4d7e-9f21-5b0c1d2e3f40",
  "userId": "d67bdd0d-dd09-49c9-9fc3-8aac1130217d",
  "event_type": "outbound_order_created",
  "schemaVersion": "1.0.0",
  "requestId": "c3e1a9b7-5d2f-4e8a-b1c4-7f6e5d4c3b2a",
  "source": "backoffice_web",
  "environment": "production",
  "appVersion": "6932e7f",
  "properties": {
    "office": "valencia", "product_id": 12, "product_category": "certification",
    "programme_id": "ventas-b2b", "quantity": 3, "currency": "EUR",
    "order_id": 877, "recipient_type": "candidate", "exit_type": "allocation", "stock_after": 6
  }
}
```

Cada esquema de `event-schemas.json` trae su propio ejemplo en `examples`, y `check_event_schemas.py` los valida todos.

## 6. Reglas comunes de emisión

1. **Allowlist cerrado.** Quien llama a `track()` construye `properties` **solo** con las claves del allowlist del evento: nunca copia objetos completos (respuestas de la API, filas, cuerpos de petición). El `TelemetryService` lleva el allowlist de cada evento instrumentado (`src/services/telemetry-catalog.ts`, que un test compara con `event-schemas.json`) y **no envía** un evento con un `event_type` desconocido, una clave fuera del allowlist, una clave obligatoria ausente o un valor con forma de email. Registra el motivo en la consola (`event_type` y clave, sin valores).
2. **Después de la confirmación.** Los eventos de negocio se emiten solo tras la respuesta 201, es decir, con la orden ya guardada. Un rechazo se emite al recibir la respuesta de error.
3. **Normalización de oficina.** La base de datos guarda `Valencia`/`Miami`; el emisor convierte a `valencia`/`miami`.
4. **Moneda.** `currency` se deriva de `office` (`valencia`→`EUR`, `miami`→`USD`) y el esquema lo impone con `if/then`. Los importes van en unidades menores enteras (`*_minor`, céntimos/centavos) para evitar errores de coma flotante. **Nunca** se convierte ni se suma EUR con USD.
5. **Idioma ≠ oficina.** `ui_language` sale del idioma activo de la interfaz y jamás se deduce de `office`. Un operador de Miami puede trabajar en español.
6. **Sin datos personales en `properties`.** Ni nombres de candidatos, clientes, consultores o agentes, ni emails, ni texto libre. Ver sección 10.
7. **Rutas, nunca URLs.** Los eventos técnicos usan `route_template` (`/inventory/products/{asset_id}`) o `route_section` (enumeración): ni ids reales en la ruta ni query strings.
8. **Versionado.** Añadir una propiedad opcional sube la versión menor (`1.1.0`). Renombrar, quitar o volver obligatoria una propiedad sube la mayor (`2.0.0`) y se publica como esquema nuevo junto al anterior durante la migración. Los consumidores aceptan cualquier versión con su misma versión mayor.
9. **Telemetría ≠ auditoría.** La fuente de verdad del stock y de quién hizo cada orden siguen siendo las tablas `inventory_asset_entries`/`inventory_asset_exits` (con `user_uuid`). La telemetría puede perder o retrasar eventos y **nunca** se usa para recalcular stock.

## 7. Fichas de eventos

<!-- GENERATED:SHEETS -->

## 8. Estrategia de entrega: stream vs. batch

Definiciones operativas para la tarea de pipeline:

- **stream**: el evento debe poder disparar una alerta o aparecer en un panel en **≤ 60 s**. Es para hechos donde **alguien tiene que actuar mientras ocurre**: material agotado que bloquea entregas, sobrecoste antes del siguiente pedido, intentos de saltarse la trazabilidad o escalar privilegios, ataques de credenciales y caídas o regresiones tras un despliegue.
- **batch**: se carga en lotes (**horario** si alimenta paneles del día, **diario** si alimenta tendencias). Es para hechos cuya decisión es **semanal o mensual**: planificar producción, rediseñar formularios, ajustar caducidades o TTL, revisar adopción y negociar tarifas.

El criterio es siempre la urgencia de la decisión y nunca la tecnología. Por eso dos eventos obligatorios (`inbound_order_created`, `outbound_order_created`) son **batch**: la decisión que alimentan (planificar producción, anticipar reposición) es semanal. Lo urgente que deriva de ellos lo cubren eventos propios en stream, calculados por la API en el momento (`kit_cost_variance_detected`, `stock_threshold_triggered`). Así la alerta no depende de esperar el lote.

La justificación de cada evento está en su ficha (sección 7) y en el campo `x-delivery-reason` de su esquema.

## 9. Throttle y debounce

Eventos que pueden repetirse mucho y cómo se limitan. Cuando un throttle descarta repeticiones, el siguiente evento enviado lleva `suppressed_count`, para no perder la magnitud.

| Evento | Riesgo de volumen | Estrategia |
|---|---|---|
| `api_latency_recorded` | Uno por petición sería el evento más voluminoso | **Agregación** en memoria por `route_template` + `http_method` + `status_class` en ventanas de **60 s**; nunca por petición. Máximo un evento por combinación activa por minuto. |
| `cache_stats_recorded` | Un contador por acierto | **Agregación** cada **5 min** por caché. |
| `user_login_failed` | Un ataque puede generar miles por minuto | **Throttle** por par `account_key` + `client_ip_key`: como mucho **1 evento cada 10 s**, con `suppressed_count`. |
| `frontend_error_captured` | Un error dentro de un bucle de render se repite sin fin | **Dedupe** por `message_fingerprint`: 1 cada **60 s** por sesión, tope de **20 eventos por sesión**, con `suppressed_count`. |
| `api_request_failed` | Reintentos durante una caída | **Dedupe** por `route_template` + `http_status`: 1 cada **30 s** por sesión, con `suppressed_count`. |
| `page_viewed` | Redirecciones encadenadas (`/` → `/login`) y re-renders | **Debounce** de **2 s** para la misma `route_section`. |
| `form_validation_failed` | Validación en cada tecla o `blur` | Solo **en el `submit`**: un evento por intento de envío. |
| `order_form_started` / `order_form_abandoned` | Muchos `input` | `{ once: true }`: **uno por instancia** de formulario. El abandono se envía con `navigator.sendBeacon` en `pagehide`. |
| `stock_threshold_triggered` | Cada salida por debajo del mínimo | **Histéresis**: solo al **cruzar** el umbral; se rearma cuando una entrada deja el stock por encima. |
| `kit_cost_variance_detected` | — | Como mucho uno por orden de entrada. |

**Envío desde el navegador:** el `TelemetryService` acumula los eventos en una cola en memoria y la envía cada **10 s** o al llegar a **20 eventos** (lo primero que ocurra). Si el envío falla (red o 5xx), reintenta hasta **3 veces** con espera exponencial (1 s, 2 s, 4 s) y después descarta el lote; un 4xx no se reintenta, porque el lote no es válido. En `visibilitychange` (pestaña oculta) y `pagehide` vacía la cola con `navigator.sendBeacon`. El destino es `NEXT_PUBLIC_TELEMETRY_ENDPOINT`: por defecto `/telemetry/events` en el mismo origen, así no lo bloquean los bloqueadores de terceros y no hace falta CORS.

## 10. Datos sensibles, PII y anonimización

| Dato | Dónde existe hoy | Tratamiento en telemetría |
|---|---|---|
| Nombre de la persona que recibe un kit (`assigned_to`) | `inventory_asset_exits` | **Nunca se emite.** Se sustituye por `recipient_type` (cliente, candidato, consultor, agente). |
| Email de usuario | login, registro, recuperación | Nunca. En el futuro `user_login_failed` (API), `account_key` = HMAC-SHA256 con una **clave aleatoria en memoria** que la API regenera cada 24 h (no es una variable de entorno): cuenta intentos en el día sin identificar a nadie ni unir días. El `TelemetryService` descarta además cualquier valor de `properties` con forma de email. |
| Identidad del usuario autenticado | `user_uuid` (TinyDB) | `userId` = id interno de la cuenta, sin seudonimizar: no identifica a una persona por sí solo y ya es el identificador que guardan las órdenes. Para un derecho de supresión se borran los eventos con ese `userId`. |
| Dirección IP | petición HTTP | Solo en los futuros eventos de seguridad de la API, como `client_ip_key` (HMAC de la red /24 o /48 con la clave diaria en memoria). Nunca la IP. |
| Token de restablecimiento | query de `/backoffice/reset-password` | Nunca: `page_viewed` usa `route_section` y no envía URL, query ni `referrer`. |
| Contraseñas, JWT | auth | Nunca, ni su longitud. |
| Nombre, email y notas de proveedores | directorio de proveedores | Solo `supplier_id` y categoría. |
| Título y descripción de incidencias, contenido CSV | incidencias y analizador | Nunca (texto libre que puede nombrar a candidatos o clientes). Solo enumeraciones y conteos. |
| Mensajes de error y stacks | navegador y API | Solo `error_name`/`exception_type` y una huella del mensaje normalizado. El detalle queda en los logs del servidor, unido por `requestId`. |
| User agent completo | navegador | No se captura: basta con `viewport_class` (3 tramos). |

**Pocos usuarios, riesgo de reidentificación.** Cada oficina tiene pocos operadores, así que un `userId` cruzado con la tabla de usuarios o con la oficina puede señalar a una persona. Los paneles de negocio agregan por `office`/`programme_id` y no muestran desgloses por `userId`. Solo el equipo técnico consulta eventos por usuario, para depurar.

## 11. Prerrequisitos en la aplicación (resueltos en la tarea de captura)

Diferencias que había entre el código y el BRIEFING, y cómo quedaron resueltas en la tarea 08. La migración `infra/migrations/0002_inventory_telemetry_fields.sql` actualiza las bases existentes; las nuevas reciben el esquema al arrancar. **No se ha aplicado a Supabase.**

| # | Diferencia original | Resolución |
|---|---|---|
| P1 | Categorías `hardware`, `peripherals`, `office_supplies`, `training_materials` | Pasan a `training_kit`, `certification` y `onboarding_equipment`. La migración convierte las antiguas: `training_materials` → `training_kit`; el resto → `onboarding_equipment`. |
| P2 | Producto sin programa | `programme_id` (slug) obligatorio al crear un producto; las filas antiguas quedan `NULL` y no emiten eventos obligatorios. |
| P3 | Entrada sin costo unitario | `unit_cost_minor` obligatorio, en la moneda de la oficina. |
| P4 | Proveedor de la entrada en texto libre | `supplier_id` de un proveedor **activo** del directorio (`GET /inventory/suppliers` alimenta el formulario). El nombre se copia del directorio. |
| P5 | Mínimo de stock solo en el navegador | `min_stock` por producto (5 por defecto). La API evalúa el cruce y devuelve `threshold_crossed`. |
| P6 | `office` como `Valencia`/`Miami` | El `TelemetryService` normaliza a `valencia`/`miami`. |
| P7 | Salida sin tipo de destinatario; `assigned_to` con nombres | `recipient_type` obligatorio. `assigned_to` nunca sale en telemetría. |
| P8 | Sin ruta de edición directa | `PUT`/`PATCH /inventory/products/{asset_id}` responden 405 con `code: direct_stock_edit_rejected` y el contexto del producto. La acción «Ajustar stock» del backoffice los provoca y emite el evento. |
| P9 | Sin endpoint de ingesta | `POST /telemetry/events` (stub: registra y responde `{"received": N}`); URL en `NEXT_PUBLIC_TELEMETRY_ENDPOINT` (frontend) y `TELEMETRY_ENDPOINT` (backend). La cabecera `X-Request-Id` queda para la fase de almacenamiento. |

## 12. Riesgos y exclusiones

### Eventos considerados y descartados

| Evento descartado | Por qué |
|---|---|
| `stock_depleted` | Duplicaría alertas: agotarse siempre es un cruce del mínimo. Se modela como `is_depleted` dentro de `stock_threshold_triggered`. |
| `product_viewed` / clics por fila | No alimenta ninguna decisión que `page_viewed` no cubra, y multiplica el volumen. No completa la frase. |
| `field_focused` / pulsaciones de tecla | Ruido y coste, y riesgo de capturar lo que se escribe. |
| `stock_recalculated` | El stock se calcula al leer (suma de entradas menos salidas); no hay un hecho que emitir. |
| `order_history_exported` | El inventario no tiene exportación hoy; el evento se diseñará si se construye. |
| `user_profile_updated` | Los cambios son de nombre y email (datos personales) y no hay decisión que dependa de ellos. |
| `supplier_deleted`, `supplier_created` | Acciones administrativas raras: su sitio es un log de auditoría, no la telemetría. `supplier_status_changed` y `supplier_rate_changed` cubren las decisiones de compras. |
| `password_reset_email_delivered` | La entrega depende de webhooks de Resend, y `RESEND_API_KEY` está vacío en producción. Se pospone hasta que el envío de email esté activo. |
| `user_registration_rejected` | Con el email duplicado como único motivo relevante, no hay decisión clara y aumenta el riesgo de enumeración de cuentas. |
| Campo «la cuenta existe» en `password_reset_requested` | Rompería internamente la protección anti-enumeración que ya prueba `test_forgot_password_unknown_email_is_indistinguishable`. |
| Geolocalización por IP | Ninguna decisión la necesita: la oficina ya viene de los datos. Además es un dato personal adicional. |

### Datos que no se capturan

- Por privacidad: nombres, emails, IPs en claro, `assigned_to`, texto libre de incidencias y proveedores, contenido de archivos CSV, contraseñas, tokens y user agent completo (detalle en la sección 10).
- Por coste: latencia por petición individual (solo agregados de 60 s) y Resource Timing completo (solo conteo y KiB de JS). El VPS de producción tiene 957 MB de RAM compartidos con otro servicio: los agregadores van en memoria, con tamaño acotado por el número de rutas.

### Riesgos

| Riesgo | Mitigación |
|---|---|
| Pérdida de un evento obligatorio (pestaña cerrada antes del envío, red caída) | `sendBeacon` en `visibilitychange`/`pagehide` y 3 reintentos con backoff. Si aun así se pierde, la orden sigue en la base de datos: la fase de pipeline puede reconciliar órdenes sin evento. |
| `userId` vinculable con la tabla de usuarios | Es una decisión explícita (id interno, sin clave de seudonimización). Mitigación: acceso a la tabla de usuarios y a los eventos por usuario limitado al equipo técnico; los paneles agregan por oficina y programa. |
| Desfase de reloj en el navegador | Todos los eventos instrumentados hoy salen del navegador con su reloj. La ingesta registrará además la hora de recepción, y los datos de negocio (stock, costes) vienen de la respuesta de la API, no del reloj. |
| Sumar EUR y USD en un panel | `currency` obligatorio en todos los eventos con importes, y regla de agregación por moneda en la tarea de reporte. |
| Esquema que no evoluciona con la app | `schemaVersion` + `check_event_schemas.py` en CI, cuando la instrumentación exista. |
| Categorías migradas mal (P1) | La correspondencia la validan Elena y Patricia antes de emitir; hasta entonces los eventos de inventario no se activan en producción. |
| Bloqueadores de anuncios descartando eventos del navegador | Endpoint del mismo origen (sección 9). Las órdenes y su stock siguen registrados en la base de datos aunque se pierda el evento. |

## 13. Almacenamiento: tabla `telemetry_events`

El endpoint `POST /telemetry/events` (`services/api/app/telemetry/router.py`) valida cada evento por separado y guarda los válidos en `public.telemetry_events`. La tabla la crea `infra/migrations/0003_telemetry_events.sql`. Un lote se escribe con **un solo `INSERT … VALUES (…), (…)`** y un único commit.

**Validación por evento.** El cuerpo se lee de forma laxa (`{"events": [...]}`, máximo 100). Cada elemento pasa dos filtros:

1. `TelemetryEvent.model_validate`, el mismo modelo de la tarea de captura, sin cambios.
2. Su propio esquema de `event-schemas.json`: allowlist cerrado, tipos, enums, rangos, la regla oficina → moneda, y el `source` y los ids no nulos que exige cada evento.

Un evento que falla suma 1 a `rejected` y el bucle sigue. La respuesta es `{"received": N, "stored": M, "rejected": R}` con HTTP 200. Si falla el almacenamiento, el endpoint responde 503 y el `TelemetryService` reintenta. El log de rechazos solo da el índice, el tipo y la regla incumplida, nunca valores.

**Mapeo envelope → fila.**

| Columna | Origen |
|---|---|
| `id` | `gen_random_uuid()` en la base de datos |
| `timestamp` | `event.timestamp` |
| `service` | `backoffice` si `source = backoffice_web`; si no, el propio `source` (`api`, `job`) |
| `event_type` | `event.event_type` |
| `level` | Tabla de niveles de abajo; `info` por defecto |
| `value` | La propiedad numérica principal del evento (tabla de abajo); `NULL` si el evento no tiene |
| `message` | Resumen `event_type · office=… · product_id=… · …`, construido solo con claves del allowlist |
| `tags` | `event.properties` (ya validado contra el allowlist) más `_envelope`: `eventId`, `sessionId`, `userId`, `schemaVersion`, `requestId`, `source`, `environment`, `appVersion` |

Las dimensiones del BRIEFING (`office`, `programme_id`, `product_category`, `currency`, `supplier_id`, `recipient_type`…) se quedan en el primer nivel de `tags`. Así se pueden consultar con el índice GIN, por ejemplo `tags @> '{"office": "valencia"}'`. `_envelope.eventId` permite deduplicar en el análisis los reintentos de un lote que sí llegó.

**Niveles** (`level`; el resto de eventos es `info`):

<!-- STORAGE:LEVELS -->
| Evento | level |
|---|---|
| `frontend_error_captured` | error |
| `view_chunk_load_failed` | error |
| `server_error_raised` | error |
| `api_request_failed` | warn |
| `stock_threshold_triggered` | warn |
| `kit_cost_variance_detected` | warn |
| `direct_stock_edit_rejected` | warn |
| `inbound_order_rejected` | warn |
| `outbound_order_rejected` | warn |
| `product_create_rejected` | warn |
| `user_login_failed` | warn |
| `resource_access_denied` | warn |
| `session_expired` | warn |
<!-- /STORAGE:LEVELS -->

**Valor numérico** (`value`; `NULL` para el resto de eventos):

<!-- STORAGE:VALUES -->
| Evento | Propiedad en `value` |
|---|---|
| `inbound_order_created` | `quantity` |
| `outbound_order_created` | `quantity` |
| `stock_threshold_triggered` | `stock_after` |
| `direct_stock_edit_rejected` | `quantity` |
| `kit_cost_variance_detected` | `variance_pct` |
| `outbound_order_rejected` | `requested_quantity` |
| `product_created` | `threshold` |
| `order_form_abandoned` | `time_in_form_ms` |
| `view_chunk_load_failed` | `failures_in_session` |
| `api_request_failed` | `duration_ms` |
| `user_login_failed` | `suppressed_count` |
| `session_expired` | `session_age_s` |
| `session_ended` | `session_duration_s` |
| `supplier_rate_changed` | `change_pct` |
| `incident_status_changed` | `time_open_s` |
| `incident_analysis_completed` | `duration_ms` |
| `api_latency_recorded` | `p95_ms` |
| `page_load_measured` | `load_ms` |
| `cache_stats_recorded` | `hits` |
<!-- /STORAGE:VALUES -->

**Garantías de la tabla:**

- Índices en `timestamp`, en `event_type` y un GIN en `tags`.
- Es inmutable: un trigger rechaza `UPDATE`, `DELETE` y `TRUNCATE`.
- RLS activado sin políticas, así que los roles `anon` y `authenticated` de Supabase no la ven. La API escribe como propietaria.
- No existe código de `UPDATE` ni de `DELETE`. Una política de retención futura tendría que ser una migración propia y revisada.

**Riesgo aceptado.** El endpoint es anónimo, porque `sendBeacon` no envía cabeceras. Lo acotan el límite de 100 eventos por lote, la validación estricta y la imposibilidad de leer la tabla desde fuera. Limitar la tasa por IP queda para cuando haya tráfico real.

## 14. Revisiones

| Fecha | Cambio |
|---|---|
| 2026-12-12 | Primera versión (PR #18). |
| 2026-12-12 | Tarea de captura (antes de emitir ningún evento, por eso se mantiene `1.0.0`): todo el tracking del backoffice pasa por `track()`; los obligatorios y los rechazos de órdenes pasan a `source: backoffice_web` y la API solo detecta (`cost_variance`, `threshold_crossed`, 405 de edición directa). `userId` = id interno (UUID) en lugar de un HMAC, sin clave de seudonimización. La huella de errores usa FNV-1a. `inbound_order_rejected` añade `supplier_unavailable`. Prerrequisitos P1–P9 resueltos. |
| 2026-12-13 | Tarea de almacenamiento: nueva sección 13 (tabla `telemetry_events`, validación por evento, mapeo envelope → fila, niveles y valor numérico). No cambia ningún evento ni allowlist, así que se mantiene `1.0.0`. |

## 15. Cómo validar este plan

```bash
cd services/api
env -u VIRTUAL_ENV uv run --with jsonschema python ../../docs/telemetry/check_event_schemas.py
```

El script comprueba:

1. que `event-schemas.json` es un JSON Schema draft-07 válido;
2. que cada ejemplo valida contra **exactamente un** esquema;
3. que una clave fuera del allowlist, un `event_type` ajeno, una moneda incoherente con la oficina o un envelope incompleto se **rechazan**;
4. que los cinco obligatorios del BRIEFING llevan sus seis campos mínimos como obligatorios;
5. que cada evento del catálogo de este Markdown tiene esquema y viceversa, con la misma clasificación y entrega.
