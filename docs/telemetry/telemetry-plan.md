# Plan de telemetría — Nexova (sistema de inventario y backoffice)

> Responde al RFI del equipo de gestión: qué datos capturar del sistema de inventario y del resto del backoffice, con qué estructura y con qué urgencia. Es un documento de diseño: **no instrumenta nada todavía**. La instrumentación es la siguiente tarea (captura de eventos).
>
> Entregables: este plan y [`event-schemas.json`](./event-schemas.json) (JSON Schema draft-07). Las fichas de eventos y los esquemas se escribieron desde una única especificación, y [`check_event_schemas.py`](./check_event_schemas.py) comprueba que siguen coincidiendo.

## 0. Resumen

| Dato | Valor |
|---|---|
| Eventos diseñados | **34** |
| Obligatorios (BRIEFING §3) | **5**: `inbound_order_created`, `outbound_order_created`, `stock_threshold_triggered`, `direct_stock_edit_rejected`, `kit_cost_variance_detected` |
| Oportunidades identificadas | **29** |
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
| 5a. Orden de entrada aceptada | `POST /inventory/orders/inbound` → 201 | `routes/inventory.py`, tras `commit()` | **`inbound_order_created`**, **`kit_cost_variance_detected`** (si aplica) |
| 5b. Orden de entrada rechazada | 404 / 422 | `routes/inventory.py` + handler de validación | `inbound_order_rejected` |
| 6a. Orden de salida aceptada | `POST /inventory/orders/outbound` → 201 | `routes/inventory.py`, tras `commit()` | **`outbound_order_created`**, **`stock_threshold_triggered`** (si cruza el mínimo) |
| 6b. Orden de salida rechazada | 400 stock insuficiente / 404 / 422 | `routes/inventory.py` | `outbound_order_rejected` |
| 7. Intento de editar el stock directamente | `PUT`/`PATCH /inventory/products/{asset_id}` o campo de stock en `POST /inventory/products` | handler de rechazo explícito (prerrequisito P8) | **`direct_stock_edit_rejected`** |
| 8. Interrupciones | Token caducado o abandono | `app.ts` (`onUnauthorized`), `pagehide` | `session_expired`, `order_form_abandoned` |
| Transversal | Latencia, 5xx y errores de JS | `main.py` (`timing_middleware`, handler 500), `lib/http.ts`, listener global | `api_latency_recorded`, `server_error_raised`, `api_request_failed`, `frontend_error_captured` |

Puntos del flujo de inventario: **11** (pasos 2–8), por encima del mínimo de 5. Incluyen los tres casos que pide el enunciado: intento directo de modificar stock (paso 7), validaciones fallidas (pasos 4, 5b y 6b) y activación del umbral mínimo (paso 6a).

**Orden de emisión dentro de una petición.** Los eventos de negocio se emiten **después** del `commit()` y en este orden: `*_order_created` → `kit_cost_variance_detected` → `stock_threshold_triggered`. Todos comparten el mismo `requestId`, así una orden y sus alertas se unen sin ambigüedad.

## 4. Catálogo completo

Cada fila completa la frase obligatoria. Si un evento no la completaba, se descartó (sección 12).

| # | `event_type` | Clasificación | Categoría | Fuente | Entrega | Frase de justificación |
|---|---|---|---|---|---|---|
| 1 | `inbound_order_created` | **obligatorio** | Negocio · inventario | `api` | batch | Capturamos `inbound_order_created` porque necesitamos saber cuánto material se produce o compra, para qué programa y con qué costo, lo que nos permite tomar la decisión de planificar la producción de material según la demanda esperada de matrículas (Elena). |
| 2 | `outbound_order_created` | **obligatorio** | Negocio · inventario | `api` | batch | Capturamos `outbound_order_created` porque necesitamos saber qué programas consumen más material y a qué ritmo, lo que nos permite tomar la decisión de anticipar la reposición antes de una ola grande de matrículas (Elena). |
| 3 | `stock_threshold_triggered` | **obligatorio** | Negocio · inventario | `api` | stream | Capturamos `stock_threshold_triggered` porque necesitamos saber con qué frecuencia un programa se queda sin material disponible, lo que nos permite tomar la decisión de ajustar el umbral mínimo o acelerar la reimpresión/reproducción de ese material. |
| 4 | `direct_stock_edit_rejected` | **obligatorio** | Negocio · inventario | `api` | stream | Capturamos `direct_stock_edit_rejected` porque necesitamos saber si el personal intenta saltarse el control de trazabilidad del material, lo que nos permite tomar la decisión de reforzar la capacitación o los permisos en la oficina donde esto ocurre con más frecuencia (Patricia). |
| 5 | `kit_cost_variance_detected` | **obligatorio** | Negocio · inventario | `api` | stream | Capturamos `kit_cost_variance_detected` porque necesitamos saber cuándo un proveedor de material sube precios de forma anómala, lo que nos permite tomar la decisión de alertar a Elena y a Laura para renegociar o buscar un proveedor alternativo. |
| 6 | `inbound_order_rejected` | oportunidad identificada | Negocio · inventario | `api` | batch | Capturamos `inbound_order_rejected` porque necesitamos saber qué productos y qué campos acumulan más errores al registrar entradas, lo que nos permite tomar la decisión de corregir el formulario de entrada o los datos del catálogo que más fallan. |
| 7 | `outbound_order_rejected` | oportunidad identificada | Negocio · inventario | `api` | batch | Capturamos `outbound_order_rejected` porque necesitamos saber cuánta demanda real queda sin atender por falta de stock y qué validaciones frenan a los operadores, lo que nos permite tomar la decisión de subir el mínimo de los productos con demanda insatisfecha y simplificar las validaciones que más fallan. |
| 8 | `product_created` | oportunidad identificada | Negocio · inventario | `api` | batch | Capturamos `product_created` porque necesitamos saber cómo crece el catálogo de material por programa, categoría y oficina, lo que nos permite tomar la decisión de detectar programas sin material propio y productos duplicados entre oficinas antes de que fragmenten el stock. |
| 9 | `product_create_rejected` | oportunidad identificada | Negocio · inventario | `api` | batch | Capturamos `product_create_rejected` porque necesitamos saber si los operadores dan de alta material que ya existe (SKU duplicado) o no entienden el formulario, lo que nos permite tomar la decisión de añadir búsqueda previa de SKU o reglas de nomenclatura por programa. |
| 10 | `order_form_started` | oportunidad identificada | Navegación | `backoffice_web` | batch | Capturamos `order_form_started` porque necesitamos saber cuántas órdenes se empiezan frente a cuántas se terminan (denominador del embudo), lo que nos permite tomar la decisión de priorizar el rediseño del formulario con peor tasa de finalización. |
| 11 | `order_form_abandoned` | oportunidad identificada | Navegación | `backoffice_web` | batch | Capturamos `order_form_abandoned` porque necesitamos saber en qué paso y por qué los operadores dejan las órdenes a medias, lo que nos permite tomar la decisión de simplificar o reordenar el campo donde más se abandona, o alargar la sesión si el motivo es la caducidad. |
| 12 | `page_viewed` | oportunidad identificada | Navegación | `backoffice_web` | batch | Capturamos `page_viewed` porque necesitamos saber qué secciones usan realmente los operadores y en qué orden, lo que nos permite tomar la decisión de simplificar, mover al menú principal o retirar secciones según su uso real. |
| 13 | `form_validation_failed` | oportunidad identificada | Errores | `backoffice_web` | batch | Capturamos `form_validation_failed` porque necesitamos saber qué campos frenan a los operadores antes de que la orden llegue a la API (los rechazos de servidor son `*_rejected`), lo que nos permite tomar la decisión de mejorar etiquetas, valores por defecto o ayudas del campo que más falla. |
| 14 | `frontend_error_captured` | oportunidad identificada | Errores | `backoffice_web` | stream | Capturamos `frontend_error_captured` porque necesitamos saber qué errores rompen la interfaz en producción y desde qué versión, lo que nos permite tomar la decisión de priorizar el arreglo o revertir el despliegue que los introdujo. |
| 15 | `view_chunk_load_failed` | oportunidad identificada | Errores | `backoffice_web` | stream | Capturamos `view_chunk_load_failed` porque necesitamos saber si la carga diferida introducida en la tarea 04 deja a operadores sin poder abrir entradas, salidas o historial, lo que nos permite tomar la decisión de revertir el despliegue o precargar las vistas críticas. |
| 16 | `api_request_failed` | oportunidad identificada | Errores | `backoffice_web` | stream | Capturamos `api_request_failed` porque necesitamos saber qué parte del backend falla visto desde el operador, incluidos cortes que el servidor no registra, lo que nos permite tomar la decisión de abrir incidente o escalar el VPS cuando la tasa de fallos supera el umbral. |
| 17 | `server_error_raised` | oportunidad identificada | Errores | `api` | stream | Capturamos `server_error_raised` porque necesitamos saber qué rutas y tipos de excepción producen 500 en producción, lo que nos permite tomar la decisión de priorizar correcciones y decidir rollback. |
| 18 | `user_login_succeeded` | oportunidad identificada | Autenticación y seguridad | `api` | batch | Capturamos `user_login_succeeded` porque necesitamos saber cuántos operadores usan el sistema cada día por rol, lo que nos permite tomar la decisión de dimensionar formación y licencias, y detectar cuentas que ya no se usan para desactivarlas. |
| 19 | `user_login_failed` | oportunidad identificada | Autenticación y seguridad | `api` | stream | Capturamos `user_login_failed` porque necesitamos saber si hay ataques de fuerza bruta o relleno de credenciales, o usuarios legítimos bloqueados, lo que nos permite tomar la decisión de activar límite de intentos o bloqueo temporal, o contactar a la oficina afectada. |
| 20 | `session_expired` | oportunidad identificada | Autenticación y seguridad | `backoffice_web` | batch | Capturamos `session_expired` porque necesitamos saber si la caducidad del token interrumpe a los operadores en mitad de una orden, lo que nos permite tomar la decisión de ajustar `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` o introducir refresh tokens. |
| 21 | `session_ended` | oportunidad identificada | Autenticación y seguridad | `backoffice_web` | batch | Capturamos `session_ended` porque necesitamos saber cuánto dura una sesión de trabajo normal, lo que nos permite tomar la decisión de fijar una caducidad de token que no corte sesiones normales (junto con `session_expired`). |
| 22 | `password_reset_requested` | oportunidad identificada | Autenticación y seguridad | `api` | batch | Capturamos `password_reset_requested` porque necesitamos saber cuántos usuarios olvidan la contraseña y si alguien abusa del endpoint, lo que nos permite tomar la decisión de mejorar el onboarding de contraseñas o endurecer el límite de peticiones. |
| 23 | `password_reset_attempted` | oportunidad identificada | Autenticación y seguridad | `api` | batch | Capturamos `password_reset_attempted` porque necesitamos saber si los enlaces de restablecimiento caducan antes de que el usuario los use, lo que nos permite tomar la decisión de ajustar la vida del token de restablecimiento o el texto del email. |
| 24 | `password_change_attempted` | oportunidad identificada | Autenticación y seguridad | `api` | batch | Capturamos `password_change_attempted` porque necesitamos saber si los usuarios cambian la contraseña y cuántas veces fallan la actual, lo que nos permite tomar la decisión de exigir o no una política de rotación y añadir ayuda en el formulario si los fallos son frecuentes. |
| 25 | `user_registered` | oportunidad identificada | Autenticación y seguridad | `api` | batch | Capturamos `user_registered` porque necesitamos saber a qué ritmo se incorporan cuentas nuevas y con qué rol, lo que nos permite tomar la decisión de planificar la formación de nuevos operadores y revisar altas con rol elevado. |
| 26 | `resource_access_denied` | oportunidad identificada | Autenticación y seguridad | `api` | stream | Capturamos `resource_access_denied` porque necesitamos saber si alguien intenta escalar privilegios o acceder a datos de otros, lo que nos permite tomar la decisión de revisar permisos o bloquear la cuenta si el patrón es sospechoso. |
| 27 | `supplier_rate_changed` | oportunidad identificada | Negocio · proveedores | `api` | batch | Capturamos `supplier_rate_changed` porque necesitamos saber qué proveedores de servicios suben su tarifa mensual y cuánto, lo que nos permite tomar la decisión de preparar la renegociación anual con datos (complementa `kit_cost_variance_detected`). |
| 28 | `supplier_status_changed` | oportunidad identificada | Negocio · proveedores | `api` | batch | Capturamos `supplier_status_changed` porque necesitamos saber cuántos proveedores se suspenden y en qué categorías, lo que nos permite tomar la decisión de buscar alternativas en categorías con suspensiones repetidas. |
| 29 | `incident_reported` | oportunidad identificada | Negocio · incidencias | `api` | batch | Capturamos `incident_reported` porque necesitamos saber qué tipo de incidencias crecen y en qué sede, lo que nos permite tomar la decisión de asignar refuerzos o revisar el proceso en la sede con más incidencias de una categoría. |
| 30 | `incident_status_changed` | oportunidad identificada | Negocio · incidencias | `api` | batch | Capturamos `incident_status_changed` porque necesitamos saber cuánto tarda cada sede en resolver cada tipo de incidencia, lo que nos permite tomar la decisión de fijar objetivos de resolución por categoría y detectar cuellos de botella. |
| 31 | `incident_analysis_completed` | oportunidad identificada | Negocio · incidencias | `api` | batch | Capturamos `incident_analysis_completed` porque necesitamos saber si el analizador CSV se usa y qué proporción de archivos llega mal formada, lo que nos permite tomar la decisión de mantener, mejorar la plantilla CSV o retirar la herramienta. |
| 32 | `api_latency_recorded` | oportunidad identificada | Rendimiento | `api` | stream | Capturamos `api_latency_recorded` porque necesitamos saber qué endpoints se degradan y cuándo, en un VPS de 957 MB compartido con otro servicio, lo que nos permite tomar la decisión de optimizar, cachear (como en la tarea 04) o ampliar el VPS. |
| 33 | `page_load_measured` | oportunidad identificada | Rendimiento | `backoffice_web` | batch | Capturamos `page_load_measured` porque necesitamos saber cuánto tarda en abrirse el backoffice en cada sección y si la carga diferida sigue reduciendo el JavaScript inicial, lo que nos permite tomar la decisión de fijar un presupuesto de rendimiento (p75 `load_ms` < 2500) y frenar cambios que lo rompan. |
| 34 | `cache_stats_recorded` | oportunidad identificada | Rendimiento | `api` | batch | Capturamos `cache_stats_recorded` porque necesitamos saber si el TTL de 30 s de las cachés de incidencias (tarea 04) acierta lo suficiente para justificarse, lo que nos permite tomar la decisión de ajustar el TTL o retirar una caché que no aporta. |

## 5. Event Envelope

Todo evento, de cualquier fuente, es un objeto JSON con **exactamente** estas claves de primer nivel. No se permiten otras (`additionalProperties: false`).

| Campo | Tipo | Regla de generación |
|---|---|---|
| `eventId` | string (UUID v4) | Lo genera el emisor al crear el evento. Clave de deduplicación en la ingesta. |
| `timestamp` | string ISO 8601 UTC (`2026-12-12T10:15:30.123Z`) | Momento del hecho, no el de envío. En la API, el reloj del servidor tras el commit. En el navegador, `new Date().toISOString()`. |
| `sessionId` | string (UUID v4) o `null` | El backoffice lo crea al cargar (antes del login, para los eventos anónimos), lo guarda en `sessionStorage` y lo renueva tras cada login correcto. Lo envía en la cabecera `X-Session-Id`. Solo es `null` en eventos agregados o en llamadas sin navegador. |
| `userId` | string `usr_` + 32 hex, o `null` | Seudónimo estable: `usr_` + primeros 32 hex de `HMAC-SHA256(TELEMETRY_PSEUDONYM_KEY, user_uuid)`. **Siempre lo calcula la API** a partir del JWT validado; un `userId` que envíe el navegador se ignora y se sustituye. `null` si no hay usuario autenticado. |
| `event_type` | string `entidad_acción` (`^[a-z]+(_[a-z]+)+$`) | Constante por esquema. |
| `schemaVersion` | string SemVer | Versión del esquema del evento (`1.0.0` hoy). |
| `requestId` | string (UUID v4) | Correlación. El navegador genera uno por llamada y lo envía en `X-Request-Id`. La API lo acepta si es un UUID v4 válido o genera uno, lo devuelve en la respuesta y lo escribe en la línea `[timing]` del log. Los eventos del navegador sin llamada a la API generan uno propio. En los agregados identifica el volcado. |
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
  "userId": "usr_2f7c9e1a4b6d8f0a3c5e7b9d1f2a4c6e",
  "event_type": "outbound_order_created",
  "schemaVersion": "1.0.0",
  "requestId": "c3e1a9b7-5d2f-4e8a-b1c4-7f6e5d4c3b2a",
  "source": "api",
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

1. **Allowlist cerrado.** El emisor construye `properties` **solo** a partir del allowlist del evento: nunca copia objetos completos (`payload.model_dump()`, filas ORM, cuerpos de petición). Antes de enviar, valida contra `event-schemas.json`. Si un evento no valida, **no se envía**: en `production` se registra un error con `event_type` y la clave ofensiva, sin valores; en `development`/`test` se lanza una excepción, para que el fallo salga en CI.
2. **Después del commit.** Los eventos de negocio se emiten solo cuando la transacción se confirma. Un rechazo se emite cuando la respuesta de error ya está decidida.
3. **Normalización de oficina.** La base de datos guarda `Valencia`/`Miami`; el emisor convierte a `valencia`/`miami`.
4. **Moneda.** `currency` se deriva de `office` (`valencia`→`EUR`, `miami`→`USD`) y el esquema lo impone con `if/then`. Los importes van en unidades menores enteras (`*_minor`, céntimos/centavos) para evitar errores de coma flotante. **Nunca** se convierte ni se suma EUR con USD.
5. **Idioma ≠ oficina.** `ui_language` sale del idioma activo de la interfaz y jamás se deduce de `office`. Un operador de Miami puede trabajar en español.
6. **Sin datos personales en `properties`.** Ni nombres de candidatos, clientes, consultores o agentes, ni emails, ni texto libre. Ver sección 10.
7. **Rutas, nunca URLs.** Los eventos técnicos usan `route_template` (`/inventory/products/{asset_id}`) o `route_section` (enumeración): ni ids reales en la ruta ni query strings.
8. **Versionado.** Añadir una propiedad opcional sube la versión menor (`1.1.0`). Renombrar, quitar o volver obligatoria una propiedad sube la mayor (`2.0.0`) y se publica como esquema nuevo junto al anterior durante la migración. Los consumidores aceptan cualquier versión con su misma versión mayor.
9. **Telemetría ≠ auditoría.** La fuente de verdad del stock y de quién hizo cada orden siguen siendo las tablas `inventory_asset_entries`/`inventory_asset_exits` (con `user_uuid`). La telemetría puede perder o retrasar eventos y **nunca** se usa para recalcular stock.

## 7. Fichas de eventos

### 1. `inbound_order_created`

- **Clasificación:** obligatorio (BRIEFING) · **Categoría:** Negocio · inventario · **Fuente:** `api`
- **Se dispara cuando:** Llega un nuevo lote de material desde un proveedor: `POST /inventory/orders/inbound` responde 201, después del commit en `inventory_asset_entries`.
- **Punto de instrumentación:** `services/api/app/routes/inventory.py` → `create_inbound_order`, tras `commit()`; nunca si la transacción falla.
- **Frase:** Capturamos `inbound_order_created` porque necesitamos saber cuánto material se produce o compra, para qué programa y con qué costo, lo que nos permite tomar la decisión de planificar la producción de material según la demanda esperada de matrículas (Elena).
- **Entrega:** **batch** — La planificación de producción de Elena es semanal; una carga horaria basta. La detección de sobrecoste no depende de este evento: la calcula la API en el momento y emite `kit_cost_variance_detected` (stream).
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `office`, `product_id`, `product_category`, `programme_id`, `quantity`, `currency`, `order_id`, `supplier_id`, `unit_cost_minor`, `total_cost_minor`, `stock_after`
- **Regla de coherencia:** `currency` = `EUR` si `office=valencia`, `USD` si `office=miami`.

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `office` | string ∈ {`valencia`, `miami`} | sí | Oficina dueña del producto/orden, normalizada a minúsculas (`Valencia`→`valencia`). |
| `product_id` | integer (≥ 1) | sí | Identificador del producto (`inventory_assets.id`). |
| `product_category` | string ∈ {`training_kit`, `certification`, `onboarding_equipment`} | sí | Categoría del BRIEFING del producto. |
| `programme_id` | string (patrón `^[a-z0-9]+(-[a-z0-9]+)*$`) | sí | Slug del programa al que pertenece el material (ej. `ventas-b2b`). |
| `quantity` | integer (≥ 1) | sí | Unidades de la orden. |
| `currency` | string ∈ {`EUR`, `USD`} | sí | Moneda de la oficina: `EUR` si `office=valencia`, `USD` si `office=miami`. Nunca se convierte. |
| `order_id` | integer (≥ 1) | sí | Id de la orden de entrada (`inventory_asset_entries.id`). |
| `supplier_id` | integer (≥ 1) | sí | Id del proveedor en el directorio de proveedores (`/suppliers`). Nunca el nombre en texto libre. |
| `unit_cost_minor` | integer (≥ 0) | sí | Costo unitario en unidades menores (céntimos/centavos) de `currency`. |
| `total_cost_minor` | integer (≥ 0) | sí | `unit_cost_minor × quantity`, en unidades menores. |
| `stock_after` | integer (≥ 0) | sí | Stock del producto tras aplicar la orden. |

### 2. `outbound_order_created`

- **Clasificación:** obligatorio (BRIEFING) · **Categoría:** Negocio · inventario · **Fuente:** `api`
- **Se dispara cuando:** Se entrega un kit o certificado a un cliente, candidato, consultor o agente: `POST /inventory/orders/outbound` responde 201, tras el commit en `inventory_asset_exits`.
- **Punto de instrumentación:** `services/api/app/routes/inventory.py` → `create_outbound_order`, tras `commit()`.
- **Frase:** Capturamos `outbound_order_created` porque necesitamos saber qué programas consumen más material y a qué ritmo, lo que nos permite tomar la decisión de anticipar la reposición antes de una ola grande de matrículas (Elena).
- **Entrega:** **batch** — El ritmo de consumo se lee en tendencias de días/semanas; carga horaria. La urgencia (quedarse sin stock) la cubre `stock_threshold_triggered` en stream.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Riesgo: la orden real guarda `assigned_to` (nombre de la persona). Sanitización: el emisor construye `properties` desde el allowlist y jamás copia `assigned_to`; el destinatario se reduce a `recipient_type`.
- **Allowlist de `properties`:** `office`, `product_id`, `product_category`, `programme_id`, `quantity`, `currency`, `order_id`, `recipient_type`, `exit_type`, `stock_after`
- **Regla de coherencia:** `currency` = `EUR` si `office=valencia`, `USD` si `office=miami`.

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `office` | string ∈ {`valencia`, `miami`} | sí | Oficina dueña del producto/orden, normalizada a minúsculas (`Valencia`→`valencia`). |
| `product_id` | integer (≥ 1) | sí | Identificador del producto (`inventory_assets.id`). |
| `product_category` | string ∈ {`training_kit`, `certification`, `onboarding_equipment`} | sí | Categoría del BRIEFING del producto. |
| `programme_id` | string (patrón `^[a-z0-9]+(-[a-z0-9]+)*$`) | sí | Slug del programa al que pertenece el material (ej. `ventas-b2b`). |
| `quantity` | integer (≥ 1) | sí | Unidades de la orden. |
| `currency` | string ∈ {`EUR`, `USD`} | sí | Moneda de la oficina: `EUR` si `office=valencia`, `USD` si `office=miami`. Nunca se convierte. |
| `order_id` | integer (≥ 1) | sí | Id de la orden de salida (`inventory_asset_exits.id`). |
| `recipient_type` | string ∈ {`client`, `candidate`, `consultant`, `support_agent`} | sí | Tipo de destinatario. Sustituye al nombre: `assigned_to` (texto libre con nombres) NUNCA se emite. |
| `exit_type` | string ∈ {`allocation`, `consumption`} | sí | Asignación temporal (se devuelve) o consumo definitivo. |
| `stock_after` | integer (≥ 0) | sí | Stock del producto tras aplicar la orden. |

### 3. `stock_threshold_triggered`

- **Clasificación:** obligatorio (BRIEFING) · **Categoría:** Negocio · inventario · **Fuente:** `api`
- **Se dispara cuando:** El stock de un producto cruza hacia abajo su mínimo configurado (`stock_before > threshold` y `stock_after <= threshold`) por una orden de salida, o el mínimo se sube por encima del stock actual. Una sola vez por cruce: se rearma cuando una entrada deja el stock por encima del mínimo.
- **Punto de instrumentación:** `services/api/app/routes/inventory.py` → `create_outbound_order` (tras commit) y el futuro endpoint que edite `min_stock`.
- **Frase:** Capturamos `stock_threshold_triggered` porque necesitamos saber con qué frecuencia un programa se queda sin material disponible, lo que nos permite tomar la decisión de ajustar el umbral mínimo o acelerar la reimpresión/reproducción de ese material.
- **Entrega:** **stream** — Un kit agotado bloquea la incorporación de una nueva contratación o la entrega de un certificado; reimprimir o reasignar lleva días, así que cada hora de retraso en saberlo cuenta.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `office`, `product_id`, `product_category`, `programme_id`, `quantity`, `currency`, `trigger_reason`, `trigger_order_id`, `stock_before`, `stock_after`, `threshold`, `is_depleted`
- **Regla de coherencia:** `currency` = `EUR` si `office=valencia`, `USD` si `office=miami`.

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `office` | string ∈ {`valencia`, `miami`} | sí | Oficina dueña del producto/orden, normalizada a minúsculas (`Valencia`→`valencia`). |
| `product_id` | integer (≥ 1) | sí | Identificador del producto (`inventory_assets.id`). |
| `product_category` | string ∈ {`training_kit`, `certification`, `onboarding_equipment`} | sí | Categoría del BRIEFING del producto. |
| `programme_id` | string (patrón `^[a-z0-9]+(-[a-z0-9]+)*$`) | sí | Slug del programa al que pertenece el material (ej. `ventas-b2b`). |
| `quantity` | integer (≥ 1) | sí | Unidades de la orden que provocó el cruce; si `trigger_reason=threshold_raised`, el stock actual (siempre ≥ 1 en ese caso). |
| `currency` | string ∈ {`EUR`, `USD`} | sí | Moneda de la oficina: `EUR` si `office=valencia`, `USD` si `office=miami`. Nunca se convierte. |
| `trigger_reason` | string ∈ {`outbound_order`, `threshold_raised`} | sí | Qué provocó el cruce. |
| `trigger_order_id` | integer \| null (≥ 1) | sí | Id de la orden de salida que provocó el cruce; `null` si `trigger_reason=threshold_raised`. |
| `stock_before` | integer (≥ 0) | sí | Stock antes del cruce. |
| `stock_after` | integer (≥ 0) | sí | Stock después del cruce. |
| `threshold` | integer (≥ 0) | sí | Mínimo configurado del producto (`min_stock`) en el momento del cruce. |
| `is_depleted` | boolean | sí | `true` si `stock_after = 0` (agotado del todo). |

### 4. `direct_stock_edit_rejected`

- **Clasificación:** obligatorio (BRIEFING) · **Categoría:** Negocio · inventario · **Fuente:** `api`
- **Se dispara cuando:** Un usuario intenta modificar el stock fuera de una orden y la API lo rechaza: `PUT`/`PATCH` sobre `/inventory/products/{asset_id}` (405) o un campo de stock (`current_stock`, `stock`, `quantity`) en el cuerpo de `POST /inventory/products` (422 `extra_forbidden`).
- **Punto de instrumentación:** Handler explícito de rechazo en `services/api/app/routes/inventory.py` (prerrequisito P8) y validación de campos prohibidos en `create_product`.
- **Frase:** Capturamos `direct_stock_edit_rejected` porque necesitamos saber si el personal intenta saltarse el control de trazabilidad del material, lo que nos permite tomar la decisión de reforzar la capacitación o los permisos en la oficina donde esto ocurre con más frecuencia (Patricia).
- **Entrega:** **stream** — Una ráfaga de intentos indica a alguien intentando saltarse la trazabilidad ahora mismo (cuenta comprometida o integración mal hecha); seguridad debe poder cortarla mientras ocurre. Patricia consume además el agregado semanal por oficina.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `office`, `product_id`, `product_category`, `programme_id`, `quantity`, `currency`, `target_resolved`, `http_method`, `route_template`, `attempted_fields`, `rejection_status`, `user_role`
- **Regla de coherencia:** `currency` = `EUR` si `office=valencia`, `USD` si `office=miami`, `null` si `office` es `null`.

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `office` | string \| null ∈ {`valencia`, `miami`} | sí | Oficina dueña del producto/orden, normalizada a minúsculas (`Valencia`→`valencia`). |
| `product_id` | integer \| null (≥ 1) | sí | Identificador del producto (`inventory_assets.id`). `null` si el intento no apunta a un producto existente. |
| `product_category` | string \| null ∈ {`training_kit`, `certification`, `onboarding_equipment`} | sí | Categoría del BRIEFING del producto. |
| `programme_id` | string \| null (patrón `^[a-z0-9]+(-[a-z0-9]+)*$`) | sí | Slug del programa al que pertenece el material (ej. `ventas-b2b`). |
| `quantity` | integer \| null | sí | Valor de stock que se intentó fijar si era un entero; `null` si no era numérico. |
| `currency` | string \| null ∈ {`EUR`, `USD`} | sí | Moneda de la oficina: `EUR` si `office=valencia`, `USD` si `office=miami`. Nunca se convierte. |
| `target_resolved` | boolean | sí | `true` si el intento apuntaba a un producto existente (las claves de inventario vienen rellenas); `false` si no (vienen `null`). |
| `http_method` | string ∈ {`GET`, `POST`, `PUT`, `PATCH`, `DELETE`} | sí | Método del intento. |
| `route_template` | string (patrón `^/[a-z0-9_/{}-]*$`) | sí | Plantilla de ruta, nunca la URL real (ej. `/inventory/products/{asset_id}`). |
| `attempted_fields` | array de string ∈ {`current_stock`, `stock`, `quantity`, `other`}, mín. 1 | sí | Campos de stock presentes en el intento. |
| `rejection_status` | integer ∈ {`403`, `405`, `422`} | sí | Código HTTP devuelto. |
| `user_role` | string ∈ {`admin`, `manager`, `user`} | sí | Rol de quien lo intentó (para decidir permisos). |

### 5. `kit_cost_variance_detected`

- **Clasificación:** obligatorio (BRIEFING) · **Categoría:** Negocio · inventario · **Fuente:** `api`
- **Se dispara cuando:** Al crear una orden de entrada, su `unit_cost_minor` difiere más de `threshold_pct` (10 %) de la mediana de las últimas 5 órdenes del mismo producto, proveedor y moneda en 365 días. Sin histórico suficiente (menos de 3 órdenes) no se emite.
- **Punto de instrumentación:** `services/api/app/routes/inventory.py` → `create_inbound_order`, tras el commit y tras emitir `inbound_order_created`.
- **Frase:** Capturamos `kit_cost_variance_detected` porque necesitamos saber cuándo un proveedor de material sube precios de forma anómala, lo que nos permite tomar la decisión de alertar a Elena y a Laura para renegociar o buscar un proveedor alternativo.
- **Entrega:** **stream** — La alerta debe llegar antes de que se confirmen más pedidos al precio nuevo; esperar al lote diario puede significar otra orden aceptada con sobrecoste.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `office`, `product_id`, `product_category`, `programme_id`, `quantity`, `currency`, `order_id`, `supplier_id`, `unit_cost_minor`, `baseline_unit_cost_minor`, `baseline_sample_size`, `variance_pct`, `threshold_pct`, `direction`
- **Regla de coherencia:** `currency` = `EUR` si `office=valencia`, `USD` si `office=miami`.

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `office` | string ∈ {`valencia`, `miami`} | sí | Oficina dueña del producto/orden, normalizada a minúsculas (`Valencia`→`valencia`). |
| `product_id` | integer (≥ 1) | sí | Identificador del producto (`inventory_assets.id`). |
| `product_category` | string ∈ {`training_kit`, `certification`, `onboarding_equipment`} | sí | Categoría del BRIEFING del producto. |
| `programme_id` | string (patrón `^[a-z0-9]+(-[a-z0-9]+)*$`) | sí | Slug del programa al que pertenece el material (ej. `ventas-b2b`). |
| `quantity` | integer (≥ 1) | sí | Unidades de la orden. |
| `currency` | string ∈ {`EUR`, `USD`} | sí | Moneda de la oficina: `EUR` si `office=valencia`, `USD` si `office=miami`. Nunca se convierte. |
| `order_id` | integer (≥ 1) | sí | Id de la orden de entrada que disparó la alerta. |
| `supplier_id` | integer (≥ 1) | sí | Id del proveedor. |
| `unit_cost_minor` | integer (≥ 0) | sí | Costo unitario de esta orden, en unidades menores. |
| `baseline_unit_cost_minor` | integer (≥ 0) | sí | Mediana histórica (últimas 5 órdenes, mismo producto + proveedor + moneda, 365 días). |
| `baseline_sample_size` | integer (≥ 3, ≤ 5) | sí | Órdenes usadas para la mediana. |
| `variance_pct` | number | sí | `(unit_cost - baseline) / baseline × 100`, con signo, 1 decimal. |
| `threshold_pct` | number | sí | Umbral aplicado (10 por defecto, configurable). |
| `direction` | string ∈ {`increase`, `decrease`} | sí | Subida (renegociar) o bajada (posible error de captura). |

### 6. `inbound_order_rejected`

- **Clasificación:** oportunidad identificada · **Categoría:** Negocio · inventario · **Fuente:** `api`
- **Se dispara cuando:** `POST /inventory/orders/inbound` responde 404 (producto inexistente), 422 (oficina distinta a la del producto) o 422 de validación.
- **Punto de instrumentación:** `services/api/app/routes/inventory.py` (404/422 propios) y el handler de `RequestValidationError` para esa ruta.
- **Frase:** Capturamos `inbound_order_rejected` porque necesitamos saber qué productos y qué campos acumulan más errores al registrar entradas, lo que nos permite tomar la decisión de corregir el formulario de entrada o los datos del catálogo que más fallan.
- **Entrega:** **batch** — Se analiza como tendencia para priorizar mejoras de formulario; nadie actúa en minutos. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `office`, `product_id`, `rejection_reason`, `failed_fields`, `http_status`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `office` | string \| null ∈ {`valencia`, `miami`} | sí | Oficina enviada en la orden si era válida; `null` si no. |
| `product_id` | integer \| null (≥ 1) | sí | Producto solicitado si existía; `null` si no. |
| `rejection_reason` | string ∈ {`product_not_found`, `office_mismatch`, `validation_failed`} | sí | Motivo del rechazo. |
| `failed_fields` | array de string (patrón `^[a-z][a-z0-9_]*$`) | sí | Nombres de los campos inválidos (solo el nombre, nunca el valor enviado). |
| `http_status` | integer ∈ {`400`, `404`, `422`} | sí | Código devuelto. |

### 7. `outbound_order_rejected`

- **Clasificación:** oportunidad identificada · **Categoría:** Negocio · inventario · **Fuente:** `api`
- **Se dispara cuando:** `POST /inventory/orders/outbound` responde 400 (stock insuficiente), 404, 422 (oficina distinta) o 422 de validación (p. ej. falta destinatario en una asignación).
- **Punto de instrumentación:** `services/api/app/routes/inventory.py` → `create_outbound_order` y el handler de validación.
- **Frase:** Capturamos `outbound_order_rejected` porque necesitamos saber cuánta demanda real queda sin atender por falta de stock y qué validaciones frenan a los operadores, lo que nos permite tomar la decisión de subir el mínimo de los productos con demanda insatisfecha y simplificar las validaciones que más fallan.
- **Entrega:** **batch** — La alerta inmediata de falta de material ya es `stock_threshold_triggered`; aquí se mide demanda perdida, que se revisa por día. Carga horaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `office`, `product_id`, `rejection_reason`, `failed_fields`, `http_status`, `requested_quantity`, `available_stock`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `office` | string \| null ∈ {`valencia`, `miami`} | sí | Oficina enviada si era válida. |
| `product_id` | integer \| null (≥ 1) | sí | Producto solicitado si existía. |
| `rejection_reason` | string ∈ {`insufficient_stock`, `product_not_found`, `office_mismatch`, `validation_failed`} | sí | Motivo del rechazo. |
| `failed_fields` | array de string (patrón `^[a-z][a-z0-9_]*$`) | sí | Nombres de los campos inválidos (solo el nombre, nunca el valor enviado). |
| `http_status` | integer ∈ {`400`, `404`, `422`} | sí | Código devuelto. |
| `requested_quantity` | integer \| null (≥ 1) | sí | Cantidad pedida si era válida. |
| `available_stock` | integer \| null (≥ 0) | sí | Stock disponible en el momento (solo con `insufficient_stock`). |

### 8. `product_created`

- **Clasificación:** oportunidad identificada · **Categoría:** Negocio · inventario · **Fuente:** `api`
- **Se dispara cuando:** `POST /inventory/products` responde 201.
- **Punto de instrumentación:** `services/api/app/routes/inventory.py` → `create_product`, tras commit.
- **Frase:** Capturamos `product_created` porque necesitamos saber cómo crece el catálogo de material por programa, categoría y oficina, lo que nos permite tomar la decisión de detectar programas sin material propio y productos duplicados entre oficinas antes de que fragmenten el stock.
- **Entrega:** **batch** — Es un cambio de catálogo poco frecuente que se revisa mensualmente. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `office`, `product_id`, `product_category`, `programme_id`, `currency`, `threshold`
- **Regla de coherencia:** `currency` = `EUR` si `office=valencia`, `USD` si `office=miami`.

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `office` | string ∈ {`valencia`, `miami`} | sí | Oficina dueña del producto/orden, normalizada a minúsculas (`Valencia`→`valencia`). |
| `product_id` | integer (≥ 1) | sí | Identificador del producto (`inventory_assets.id`). |
| `product_category` | string ∈ {`training_kit`, `certification`, `onboarding_equipment`} | sí | Categoría del BRIEFING del producto. |
| `programme_id` | string (patrón `^[a-z0-9]+(-[a-z0-9]+)*$`) | sí | Slug del programa al que pertenece el material (ej. `ventas-b2b`). |
| `currency` | string ∈ {`EUR`, `USD`} | sí | Moneda de la oficina: `EUR` si `office=valencia`, `USD` si `office=miami`. Nunca se convierte. |
| `threshold` | integer (≥ 0) | sí | Mínimo (`min_stock`) con el que nace el producto. |

### 9. `product_create_rejected`

- **Clasificación:** oportunidad identificada · **Categoría:** Negocio · inventario · **Fuente:** `api`
- **Se dispara cuando:** `POST /inventory/products` responde 409 (SKU duplicado) o 422 de validación (sin contar campos de stock, que son `direct_stock_edit_rejected`).
- **Punto de instrumentación:** `services/api/app/routes/inventory.py` → `create_product` y handler de validación.
- **Frase:** Capturamos `product_create_rejected` porque necesitamos saber si los operadores dan de alta material que ya existe (SKU duplicado) o no entienden el formulario, lo que nos permite tomar la decisión de añadir búsqueda previa de SKU o reglas de nomenclatura por programa.
- **Entrega:** **batch** — Mejora de catálogo, sin urgencia operativa. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `office`, `product_category`, `rejection_reason`, `failed_fields`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `office` | string \| null ∈ {`valencia`, `miami`} | sí | Oficina enviada si era válida. |
| `product_category` | string \| null ∈ {`training_kit`, `certification`, `onboarding_equipment`} | sí | Categoría enviada si era válida. |
| `rejection_reason` | string ∈ {`duplicate_sku`, `validation_failed`} | sí | Motivo. |
| `failed_fields` | array de string (patrón `^[a-z][a-z0-9_]*$`) | sí | Nombres de los campos inválidos (solo el nombre, nunca el valor enviado). |

### 10. `order_form_started`

- **Clasificación:** oportunidad identificada · **Categoría:** Navegación · **Fuente:** `backoffice_web`
- **Se dispara cuando:** Primera interacción (primer `input` o `change`) en el formulario de entrada, salida o alta de producto, una vez por instancia del formulario.
- **Punto de instrumentación:** `uis/backoffice/inventory/src/views/inbound.ts`, `outbound.ts`, `products.ts` (listener `input` con `{ once: true }`).
- **Frase:** Capturamos `order_form_started` porque necesitamos saber cuántas órdenes se empiezan frente a cuántas se terminan (denominador del embudo), lo que nos permite tomar la decisión de priorizar el rediseño del formulario con peor tasa de finalización.
- **Entrega:** **batch** — El embudo se analiza por semana; carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `form`, `ui_language`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `form` | string ∈ {`inbound_order`, `outbound_order`, `product_create`} | sí | Formulario. |
| `ui_language` | string ∈ {`es`, `en`} | sí | Idioma de la interfaz; independiente de la oficina. |

### 11. `order_form_abandoned`

- **Clasificación:** oportunidad identificada · **Categoría:** Navegación · **Fuente:** `backoffice_web`
- **Se dispara cuando:** Un formulario con `order_form_started` se abandona sin respuesta 201: cambio de ruta, cierre de pestaña (`pagehide` + `sendBeacon`) o sesión caducada.
- **Punto de instrumentación:** Mismas vistas; limpieza al salir de la vista y listener `pagehide`.
- **Frase:** Capturamos `order_form_abandoned` porque necesitamos saber en qué paso y por qué los operadores dejan las órdenes a medias, lo que nos permite tomar la decisión de simplificar o reordenar el campo donde más se abandona, o alargar la sesión si el motivo es la caducidad.
- **Entrega:** **batch** — Decisión de diseño de producto, semanal. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `form`, `last_field`, `time_in_form_ms`, `had_validation_error`, `exit_reason`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `form` | string ∈ {`inbound_order`, `outbound_order`, `product_create`} | sí | Formulario. |
| `last_field` | string (patrón `^[a-z][a-z0-9_]*$`) | sí | Último campo tocado (nombre, nunca su valor). |
| `time_in_form_ms` | integer (≥ 0) | sí | Tiempo desde `order_form_started`. |
| `had_validation_error` | boolean | sí | Si hubo algún `form_validation_failed` o rechazo de la API antes de abandonar. |
| `exit_reason` | string ∈ {`navigated_away`, `page_closed`, `session_expired`} | sí | Cómo terminó. |

### 12. `page_viewed`

- **Clasificación:** oportunidad identificada · **Categoría:** Navegación · **Fuente:** `backoffice_web`
- **Se dispara cuando:** El router de la SPA termina de renderizar una sección (y en las páginas estáticas: proveedores, incidencias, análisis), con debounce de 2 s para la misma sección.
- **Punto de instrumentación:** `uis/backoffice/inventory/src/app.ts` (función `navigate`/render) y el `<script>` de cada página estática.
- **Frase:** Capturamos `page_viewed` porque necesitamos saber qué secciones usan realmente los operadores y en qué orden, lo que nos permite tomar la decisión de simplificar, mover al menú principal o retirar secciones según su uso real.
- **Entrega:** **batch** — Uso agregado por semana; carga diaria.
- **`userId`:** seudónimo o `null` si no hay sesión iniciada · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Riesgo: la URL de restablecimiento lleva un token. Sanitización: solo se emite `route_section` (enumeración); la URL, la query y el `referrer` no se envían.
- **Allowlist de `properties`:** `route_section`, `previous_section`, `ui_language`, `viewport_class`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `route_section` | string ∈ {`login`, `register`, `forgot_password`, `reset_password`, `products`, `inbound_order`, `outbound_order`, `order_history`, `profile`, `change_password`, `suppliers`, `incidents`, `incidents_analysis`, `other`} | sí | Sección lógica. NUNCA la URL: `/reset-password?token=` lleva un secreto en la query. |
| `previous_section` | string \| null ∈ {`login`, `register`, `forgot_password`, `reset_password`, `products`, `inbound_order`, `outbound_order`, `order_history`, `profile`, `change_password`, `suppliers`, `incidents`, `incidents_analysis`, `other`} | sí | Sección anterior en la misma sesión. |
| `ui_language` | string ∈ {`es`, `en`} | sí | Idioma de la interfaz; independiente de la oficina. |
| `viewport_class` | string ∈ {`mobile`, `tablet`, `desktop`} | sí | Ancho de ventana en 3 tramos (no el user agent). |

### 13. `form_validation_failed`

- **Clasificación:** oportunidad identificada · **Categoría:** Errores · **Fuente:** `backoffice_web`
- **Se dispara cuando:** La validación del navegador bloquea un envío (antes de llamar a la API). Una vez por intento de envío, no por tecla ni por `blur`.
- **Punto de instrumentación:** Manejadores `submit` de las vistas de `uis/backoffice/inventory/src/views/` y de `suppliers`/`incidents`.
- **Frase:** Capturamos `form_validation_failed` porque necesitamos saber qué campos frenan a los operadores antes de que la orden llegue a la API (los rechazos de servidor son `*_rejected`), lo que nos permite tomar la decisión de mejorar etiquetas, valores por defecto o ayudas del campo que más falla.
- **Entrega:** **batch** — Mejora de UX, semanal. Carga diaria.
- **`userId`:** seudónimo o `null` si no hay sesión iniciada · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `form`, `failed_fields`, `product_id`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `form` | string ∈ {`inbound_order`, `outbound_order`, `product_create`, `login`, `register`, `change_password`, `reset_password`, `supplier_create`, `incident_report`} | sí | Formulario. |
| `failed_fields` | array de string (patrón `^[a-z][a-z0-9_]*$`), mín. 1 | sí | Nombres de los campos inválidos (solo el nombre, nunca el valor enviado). |
| `product_id` | integer \| null (≥ 1) | sí | Producto seleccionado, si el formulario es de inventario. |

### 14. `frontend_error_captured`

- **Clasificación:** oportunidad identificada · **Categoría:** Errores · **Fuente:** `backoffice_web`
- **Se dispara cuando:** Error JavaScript no capturado (`window.onerror`) o promesa rechazada sin manejar (`unhandledrejection`).
- **Punto de instrumentación:** Listener global registrado en `uis/backoffice/inventory/src/main.ts` y en las páginas estáticas.
- **Frase:** Capturamos `frontend_error_captured` porque necesitamos saber qué errores rompen la interfaz en producción y desde qué versión, lo que nos permite tomar la decisión de priorizar el arreglo o revertir el despliegue que los introdujo.
- **Entrega:** **stream** — Un error nuevo tras un despliegue puede impedir registrar órdenes en toda una oficina; hay que verlo en minutos para revertir.
- **`userId`:** seudónimo o `null` si no hay sesión iniciada · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Riesgo: los mensajes y stacks pueden incluir datos tecleados (emails, nombres). Sanitización: solo se envía la huella del mensaje normalizado; nunca el mensaje, el stack ni variables.
- **Allowlist de `properties`:** `error_name`, `message_fingerprint`, `source_file`, `line`, `column`, `route_section`, `suppressed_count`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `error_name` | string (patrón `^[A-Za-z][A-Za-z0-9_]*$`) | sí | Clase del error (`TypeError`). |
| `message_fingerprint` | string (patrón `^[0-9a-f]{16}$`) | sí | SHA-256 (16 hex) del mensaje tras sustituir números, emails y comillas por marcadores. El mensaje no se envía. |
| `source_file` | string (patrón `^[A-Za-z0-9._-]+\.js$`) | sí | Nombre del fichero del bundle, sin ruta ni query. |
| `line` | integer (≥ 0) | sí | Línea. |
| `column` | integer (≥ 0) | sí | Columna. |
| `route_section` | string ∈ {`login`, `register`, `forgot_password`, `reset_password`, `products`, `inbound_order`, `outbound_order`, `order_history`, `profile`, `change_password`, `suppliers`, `incidents`, `incidents_analysis`, `other`} | sí | Sección donde ocurrió. |
| `suppressed_count` | integer (≥ 0) | sí | Repeticiones del mismo `message_fingerprint` omitidas por el throttle desde el último envío. |

### 15. `view_chunk_load_failed`

- **Clasificación:** oportunidad identificada · **Categoría:** Errores · **Fuente:** `backoffice_web`
- **Se dispara cuando:** Falla el `import()` de una vista diferida en `lazyView` (red caída o bundle viejo tras un despliegue).
- **Punto de instrumentación:** `uis/backoffice/inventory/src/lazy.ts`, en el `catch` de `load()`.
- **Frase:** Capturamos `view_chunk_load_failed` porque necesitamos saber si la carga diferida introducida en la tarea 04 deja a operadores sin poder abrir entradas, salidas o historial, lo que nos permite tomar la decisión de revertir el despliegue o precargar las vistas críticas.
- **Entrega:** **stream** — Tras un despliegue, un chunk que falta bloquea a todos los operadores en esa vista; detectarlo en minutos decide el rollback.
- **`userId`:** seudónimo o `null` si no hay sesión iniciada · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `view`, `failures_in_session`, `network_online`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `view` | string ∈ {`inbound_order`, `outbound_order`, `order_history`, `profile`, `change_password`} | sí | Vista diferida. |
| `failures_in_session` | integer (≥ 1) | sí | Fallos de esa vista en la sesión (lazyView reintenta en la siguiente navegación). |
| `network_online` | boolean | sí | `navigator.onLine` al fallar, para separar cortes de red de bundles rotos. |

### 16. `api_request_failed`

- **Clasificación:** oportunidad identificada · **Categoría:** Errores · **Fuente:** `backoffice_web`
- **Se dispara cuando:** Una llamada del cliente HTTP (`lib/http.ts`) termina en error de red, timeout o 5xx. Los 4xx son validaciones de negocio y tienen sus propios eventos.
- **Punto de instrumentación:** `uis/backoffice/inventory/src/lib/http.ts`, en el manejo de respuesta/excepción.
- **Frase:** Capturamos `api_request_failed` porque necesitamos saber qué parte del backend falla visto desde el operador, incluidos cortes que el servidor no registra, lo que nos permite tomar la decisión de abrir incidente o escalar el VPS cuando la tasa de fallos supera el umbral.
- **Entrega:** **stream** — Una racha de 5xx o errores de red es una caída en curso; operaciones necesita saberlo en minutos.
- **`userId`:** seudónimo o `null` si no hay sesión iniciada · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `route_template`, `http_method`, `http_status`, `failure_kind`, `duration_ms`, `suppressed_count`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `route_template` | string (patrón `^/[a-z0-9_/{}-]*$`) | sí | Plantilla de la ruta llamada. |
| `http_method` | string ∈ {`GET`, `POST`, `PUT`, `PATCH`, `DELETE`} | sí | Método. |
| `http_status` | integer (≥ 0, ≤ 599) | sí | Código; 0 si no hubo respuesta. |
| `failure_kind` | string ∈ {`network_error`, `timeout`, `server_error`} | sí | Tipo de fallo. |
| `duration_ms` | integer (≥ 0) | sí | Duración hasta el fallo. |
| `suppressed_count` | integer (≥ 0) | sí | Repeticiones omitidas por el throttle. |

### 17. `server_error_raised`

- **Clasificación:** oportunidad identificada · **Categoría:** Errores · **Fuente:** `api`
- **Se dispara cuando:** Una excepción no controlada termina en 500.
- **Punto de instrumentación:** Exception handler global en `services/api/app/main.py`.
- **Frase:** Capturamos `server_error_raised` porque necesitamos saber qué rutas y tipos de excepción producen 500 en producción, lo que nos permite tomar la decisión de priorizar correcciones y decidir rollback.
- **Entrega:** **stream** — Un 500 en órdenes significa material que no se registra; hay que reaccionar en minutos.
- **`userId`:** seudónimo o `null` si no hay sesión iniciada · **`sessionId`:** UUID si la petición trae `X-Session-Id`; si no, `null`
- **PII / datos sensibles:** Riesgo: mensajes de excepción con valores de SQL o del cuerpo. Sanitización: solo la clase; el detalle va a los logs del servidor con el mismo `requestId`.
- **Allowlist de `properties`:** `route_template`, `http_method`, `exception_type`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `route_template` | string (patrón `^/[a-z0-9_/{}-]*$`) | sí | Plantilla de ruta. |
| `http_method` | string ∈ {`GET`, `POST`, `PUT`, `PATCH`, `DELETE`} | sí | Método. |
| `exception_type` | string (patrón `^[A-Za-z_][A-Za-z0-9_.]*$`) | sí | Clase de la excepción. Sin mensaje ni stack. |

### 18. `user_login_succeeded`

- **Clasificación:** oportunidad identificada · **Categoría:** Autenticación y seguridad · **Fuente:** `api`
- **Se dispara cuando:** `POST /auth/login` devuelve 200 con token.
- **Punto de instrumentación:** `services/api/app/routes/authentication.py` → `login`.
- **Frase:** Capturamos `user_login_succeeded` porque necesitamos saber cuántos operadores usan el sistema cada día por rol, lo que nos permite tomar la decisión de dimensionar formación y licencias, y detectar cuentas que ya no se usan para desactivarlas.
- **Entrega:** **batch** — Adopción diaria/semanal. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** `userId` va seudonimizado (HMAC). El email del login nunca se emite.
- **Allowlist de `properties`:** `user_role`, `client`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `user_role` | string ∈ {`admin`, `manager`, `user`} | sí | Rol del usuario. |
| `client` | string ∈ {`backoffice_web`, `api_client`} | sí | `backoffice_web` si llega `X-Session-Id`; si no, `api_client`. |

### 19. `user_login_failed`

- **Clasificación:** oportunidad identificada · **Categoría:** Autenticación y seguridad · **Fuente:** `api`
- **Se dispara cuando:** `POST /auth/login` responde 401 (credenciales inválidas o cuenta inactiva) o 422.
- **Punto de instrumentación:** `services/api/app/routes/authentication.py` → `login`.
- **Frase:** Capturamos `user_login_failed` porque necesitamos saber si hay ataques de fuerza bruta o relleno de credenciales, o usuarios legítimos bloqueados, lo que nos permite tomar la decisión de activar límite de intentos o bloqueo temporal, o contactar a la oficina afectada.
- **Entrega:** **stream** — Un ataque de credenciales se frena mientras ocurre; un lote diario llega tarde.
- **`userId`:** siempre `null` · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Contiene datos personales seudonimizados: email e IP. Sanitización: nunca en claro; HMAC con clave diaria rotada y descartada a las 48 h. `userId` siempre `null` para no revelar si la cuenta existe.
- **Allowlist de `properties`:** `failure_reason`, `account_key`, `client_ip_key`, `suppressed_count`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `failure_reason` | string ∈ {`invalid_credentials`, `inactive_account`, `validation_failed`} | sí | Motivo interno (la respuesta al cliente no cambia). |
| `account_key` | string (patrón `^ak_[0-9a-f]{16}$`) | sí | HMAC-SHA256 del email normalizado con clave que rota cada 24 h (16 hex). Permite contar intentos por cuenta en el día, no identificarla ni unir días. |
| `client_ip_key` | string (patrón `^ip_[0-9a-f]{16}$`) | sí | HMAC-SHA256 de la IP (IPv4 /24, IPv6 /48) con la misma clave diaria. |
| `suppressed_count` | integer (≥ 0) | sí | Intentos del mismo par cuenta+IP omitidos por el throttle (1 evento cada 10 s). |

### 20. `session_expired`

- **Clasificación:** oportunidad identificada · **Categoría:** Autenticación y seguridad · **Fuente:** `backoffice_web`
- **Se dispara cuando:** Una petición autenticada recibe 401 y la app cierra la sesión (`onUnauthorized` en `app.ts`).
- **Punto de instrumentación:** `uis/backoffice/inventory/src/app.ts` (handler AUTH02-10), antes de redirigir al login.
- **Frase:** Capturamos `session_expired` porque necesitamos saber si la caducidad del token interrumpe a los operadores en mitad de una orden, lo que nos permite tomar la decisión de ajustar `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` o introducir refresh tokens.
- **Entrega:** **batch** — Se ajusta una configuración tras ver la tendencia semanal. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `reason`, `session_age_s`, `route_section`, `had_unsaved_form`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `reason` | string ∈ {`token_expired`, `token_invalid`} | sí | `token_expired` si el `exp` del JWT (leído sin verificar) ya pasó. |
| `session_age_s` | integer (≥ 0) | sí | Segundos desde el login. |
| `route_section` | string ∈ {`login`, `register`, `forgot_password`, `reset_password`, `products`, `inbound_order`, `outbound_order`, `order_history`, `profile`, `change_password`, `suppliers`, `incidents`, `incidents_analysis`, `other`} | sí | Sección donde caducó. |
| `had_unsaved_form` | boolean | sí | Si había un formulario empezado sin enviar (trabajo perdido). |

### 21. `session_ended`

- **Clasificación:** oportunidad identificada · **Categoría:** Autenticación y seguridad · **Fuente:** `backoffice_web`
- **Se dispara cuando:** El usuario pulsa «Cerrar sesión» (`data-logout`).
- **Punto de instrumentación:** `uis/backoffice/inventory/src/app.ts` → `onLogout`, antes de `session.logout()`.
- **Frase:** Capturamos `session_ended` porque necesitamos saber cuánto dura una sesión de trabajo normal, lo que nos permite tomar la decisión de fijar una caducidad de token que no corte sesiones normales (junto con `session_expired`).
- **Entrega:** **batch** — Dato de configuración, revisión mensual. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `session_duration_s`, `route_section`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `session_duration_s` | integer (≥ 0) | sí | Segundos desde el login. |
| `route_section` | string ∈ {`login`, `register`, `forgot_password`, `reset_password`, `products`, `inbound_order`, `outbound_order`, `order_history`, `profile`, `change_password`, `suppliers`, `incidents`, `incidents_analysis`, `other`} | sí | Sección al salir. |

### 22. `password_reset_requested`

- **Clasificación:** oportunidad identificada · **Categoría:** Autenticación y seguridad · **Fuente:** `api`
- **Se dispara cuando:** `POST /auth/forgot-password` responde 202/200 (aceptada) o 429 (límite).
- **Punto de instrumentación:** `services/api/app/routes/password.py` → `forgot_password`.
- **Frase:** Capturamos `password_reset_requested` porque necesitamos saber cuántos usuarios olvidan la contraseña y si alguien abusa del endpoint, lo que nos permite tomar la decisión de mejorar el onboarding de contraseñas o endurecer el límite de peticiones.
- **Entrega:** **batch** — Tendencia semanal; el abuso masivo ya se ve en `user_login_failed` (stream). Carga diaria.
- **`userId`:** siempre `null` · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Respeta la protección anti-enumeración: ni email ni «la cuenta existe». IP solo seudonimizada.
- **Allowlist de `properties`:** `outcome`, `client_ip_key`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `outcome` | string ∈ {`accepted`, `rate_limited`} | sí | Resultado. Nunca si el email existe. |
| `client_ip_key` | string (patrón `^ip_[0-9a-f]{16}$`) | sí | IP seudonimizada (clave diaria). |

### 23. `password_reset_attempted`

- **Clasificación:** oportunidad identificada · **Categoría:** Autenticación y seguridad · **Fuente:** `api`
- **Se dispara cuando:** `POST /auth/reset-password` termina (200, 400 por token inválido/caducado, 422).
- **Punto de instrumentación:** `services/api/app/routes/password.py` → `reset_password`.
- **Frase:** Capturamos `password_reset_attempted` porque necesitamos saber si los enlaces de restablecimiento caducan antes de que el usuario los use, lo que nos permite tomar la decisión de ajustar la vida del token de restablecimiento o el texto del email.
- **Entrega:** **batch** — Ajuste de configuración, semanal. Carga diaria.
- **`userId`:** seudónimo o `null` si no hay sesión iniciada · **`sessionId`:** obligatorio
- **PII / datos sensibles:** El token nunca se emite. `userId` solo si `succeeded`.
- **Allowlist de `properties`:** `outcome`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `outcome` | string ∈ {`succeeded`, `invalid_or_expired_token`, `validation_failed`} | sí | Resultado. |

### 24. `password_change_attempted`

- **Clasificación:** oportunidad identificada · **Categoría:** Autenticación y seguridad · **Fuente:** `api`
- **Se dispara cuando:** `POST /auth/change-password` termina (200, 400, 401, 422).
- **Punto de instrumentación:** `services/api/app/routes/password.py` → `change_password`.
- **Frase:** Capturamos `password_change_attempted` porque necesitamos saber si los usuarios cambian la contraseña y cuántas veces fallan la actual, lo que nos permite tomar la decisión de exigir o no una política de rotación y añadir ayuda en el formulario si los fallos son frecuentes.
- **Entrega:** **batch** — Higiene de seguridad, mensual. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Ninguna contraseña ni longitud de contraseña se emite.
- **Allowlist de `properties`:** `outcome`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `outcome` | string ∈ {`succeeded`, `wrong_current_password`, `same_as_current`, `validation_failed`} | sí | Resultado. |

### 25. `user_registered`

- **Clasificación:** oportunidad identificada · **Categoría:** Autenticación y seguridad · **Fuente:** `api`
- **Se dispara cuando:** `POST /users` responde 201.
- **Punto de instrumentación:** `services/api/app/routes/users.py` → `create_user`.
- **Frase:** Capturamos `user_registered` porque necesitamos saber a qué ritmo se incorporan cuentas nuevas y con qué rol, lo que nos permite tomar la decisión de planificar la formación de nuevos operadores y revisar altas con rol elevado.
- **Entrega:** **batch** — Revisión semanal. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Ni nombre ni email; `userId` seudonimizado de la cuenta creada.
- **Allowlist de `properties`:** `user_role`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `user_role` | string ∈ {`admin`, `manager`, `user`} | sí | Rol asignado. |

### 26. `resource_access_denied`

- **Clasificación:** oportunidad identificada · **Categoría:** Autenticación y seguridad · **Fuente:** `api`
- **Se dispara cuando:** La API responde 403 (acceso a otro usuario, cambio de rol o privilegios sin ser admin, rol insuficiente).
- **Punto de instrumentación:** `services/api/app/routes/users.py` (403 propios) y `require_roles` en `services/api/app/auth.py`.
- **Frase:** Capturamos `resource_access_denied` porque necesitamos saber si alguien intenta escalar privilegios o acceder a datos de otros, lo que nos permite tomar la decisión de revisar permisos o bloquear la cuenta si el patrón es sospechoso.
- **Entrega:** **stream** — Un intento de escalada es un incidente de seguridad en curso; hay que verlo en minutos.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `route_template`, `http_method`, `user_role`, `denial_reason`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `route_template` | string (patrón `^/[a-z0-9_/{}-]*$`) | sí | Plantilla de ruta. |
| `http_method` | string ∈ {`GET`, `POST`, `PUT`, `PATCH`, `DELETE`} | sí | Método. |
| `user_role` | string ∈ {`admin`, `manager`, `user`} | sí | Rol de quien lo intentó. |
| `denial_reason` | string ∈ {`other_user_resource`, `role_change_not_allowed`, `privilege_change_not_allowed`, `role_required`} | sí | Motivo. |

### 27. `supplier_rate_changed`

- **Clasificación:** oportunidad identificada · **Categoría:** Negocio · proveedores · **Fuente:** `api`
- **Se dispara cuando:** `PATCH /suppliers/{supplier_id}/rate` responde 200.
- **Punto de instrumentación:** `services/api/app/routes/suppliers.py` → `update_rate`.
- **Frase:** Capturamos `supplier_rate_changed` porque necesitamos saber qué proveedores de servicios suben su tarifa mensual y cuánto, lo que nos permite tomar la decisión de preparar la renegociación anual con datos (complementa `kit_cost_variance_detected`).
- **Entrega:** **batch** — Las tarifas mensuales se negocian por contrato; revisión mensual. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Excluye `name`, `contact_email` y `notes` del proveedor (contacto personal y texto libre).
- **Allowlist de `properties`:** `supplier_id`, `supplier_category`, `currency`, `previous_rate_minor`, `new_rate_minor`, `change_pct`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `supplier_id` | integer (≥ 1) | sí | Id del proveedor. |
| `supplier_category` | string ∈ {`job_boards`, `ats_software`, `assessment_tools`, `training_platforms`, `payroll_and_hr_software`, `video_interview`, `background_check`, `office_and_facilities`, `it_and_software_licenses`} | sí | Categoría del proveedor. |
| `currency` | string ∈ {`EUR`, `USD`} | sí | Moneda del contrato del proveedor. |
| `previous_rate_minor` | integer (≥ 0) | sí | Tarifa anterior en unidades menores. |
| `new_rate_minor` | integer (≥ 0) | sí | Tarifa nueva en unidades menores. |
| `change_pct` | number | sí | Variación porcentual con signo. |

### 28. `supplier_status_changed`

- **Clasificación:** oportunidad identificada · **Categoría:** Negocio · proveedores · **Fuente:** `api`
- **Se dispara cuando:** `PATCH /suppliers/{supplier_id}/status` responde 200.
- **Punto de instrumentación:** `services/api/app/routes/suppliers.py` → `update_status`.
- **Frase:** Capturamos `supplier_status_changed` porque necesitamos saber cuántos proveedores se suspenden y en qué categorías, lo que nos permite tomar la decisión de buscar alternativas en categorías con suspensiones repetidas.
- **Entrega:** **batch** — Decisión de compras, mensual. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `supplier_id`, `previous_status`, `new_status`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `supplier_id` | integer (≥ 1) | sí | Id del proveedor. |
| `previous_status` | string ∈ {`active`, `suspended`} | sí | Estado anterior. |
| `new_status` | string ∈ {`active`, `suspended`} | sí | Estado nuevo. |

### 29. `incident_reported`

- **Clasificación:** oportunidad identificada · **Categoría:** Negocio · incidencias · **Fuente:** `api`
- **Se dispara cuando:** `POST /incidents` responde 201.
- **Punto de instrumentación:** `services/api/app/incidents/router.py` → `create_incident`, tras commit (junto a `_invalidate_incident_reads`).
- **Frase:** Capturamos `incident_reported` porque necesitamos saber qué tipo de incidencias crecen y en qué sede, lo que nos permite tomar la decisión de asignar refuerzos o revisar el proceso en la sede con más incidencias de una categoría.
- **Entrega:** **batch** — El panel de incidencias ya muestra el día; la telemetría alimenta tendencias. Carga horaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Excluye `title` y `description` (texto libre que puede nombrar a candidatos o clientes).
- **Allowlist de `properties`:** `incident_id`, `incident_category`, `origin`, `branch`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `incident_id` | integer (≥ 1) | sí | Id de la incidencia. |
| `incident_category` | string ∈ {`technical_failure`, `process_error`, `client_complaint`, `candidate_issue`, `staff_issue`, `sla_breach`, `data_quality`, `other`} | sí | Categoría. |
| `origin` | string ∈ {`customer`, `branch`, `internal`} | sí | Origen. |
| `branch` | string ∈ {`central`, `valencia_operations`, `miami_office`, `remote`} | sí | Sede. |

### 30. `incident_status_changed`

- **Clasificación:** oportunidad identificada · **Categoría:** Negocio · incidencias · **Fuente:** `api`
- **Se dispara cuando:** `PATCH /incidents/{incident_id}/status` responde 200.
- **Punto de instrumentación:** `services/api/app/incidents/router.py` → `update_status`, tras commit.
- **Frase:** Capturamos `incident_status_changed` porque necesitamos saber cuánto tarda cada sede en resolver cada tipo de incidencia, lo que nos permite tomar la decisión de fijar objetivos de resolución por categoría y detectar cuellos de botella.
- **Entrega:** **batch** — Métrica de gestión semanal. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `incident_id`, `incident_category`, `branch`, `previous_status`, `new_status`, `time_open_s`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `incident_id` | integer (≥ 1) | sí | Id. |
| `incident_category` | string ∈ {`technical_failure`, `process_error`, `client_complaint`, `candidate_issue`, `staff_issue`, `sla_breach`, `data_quality`, `other`} | sí | Categoría. |
| `branch` | string ∈ {`central`, `valencia_operations`, `miami_office`, `remote`} | sí | Sede. |
| `previous_status` | string ∈ {`open`, `in_progress`, `resolved`, `discarded`} | sí | Estado anterior. |
| `new_status` | string ∈ {`open`, `in_progress`, `resolved`, `discarded`} | sí | Estado nuevo. |
| `time_open_s` | integer (≥ 0) | sí | Segundos desde la creación. |

### 31. `incident_analysis_completed`

- **Clasificación:** oportunidad identificada · **Categoría:** Negocio · incidencias · **Fuente:** `api`
- **Se dispara cuando:** `POST /incidents/analyze` (analizador CSV) termina con 200 o 400.
- **Punto de instrumentación:** `services/api/app/api/routes/incidents.py` → `analyze_incidents`.
- **Frase:** Capturamos `incident_analysis_completed` porque necesitamos saber si el analizador CSV se usa y qué proporción de archivos llega mal formada, lo que nos permite tomar la decisión de mantener, mejorar la plantilla CSV o retirar la herramienta.
- **Entrega:** **batch** — Uso de herramienta, mensual. Carga diaria.
- **`userId`:** obligatorio (seudónimo) · **`sessionId`:** obligatorio
- **PII / datos sensibles:** Ni el nombre del archivo ni su contenido (incidencias con texto libre).
- **Allowlist de `properties`:** `outcome`, `file_size_kb`, `rows_total`, `duration_ms`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `outcome` | string ∈ {`succeeded`, `rejected`} | sí | Resultado. |
| `file_size_kb` | integer (≥ 0) | sí | Tamaño del archivo. |
| `rows_total` | integer \| null (≥ 0) | sí | Filas leídas, si se pudo parsear. |
| `duration_ms` | integer (≥ 0) | sí | Duración del análisis. |

### 32. `api_latency_recorded`

- **Clasificación:** oportunidad identificada · **Categoría:** Rendimiento · **Fuente:** `api`
- **Se dispara cuando:** Cada 60 s, por cada combinación ruta+método+clase de estado con tráfico, el middleware `timing_middleware` vuelca el agregado de la ventana (nunca un evento por petición).
- **Punto de instrumentación:** `services/api/app/main.py` → `timing_middleware` (ya mide la duración) + agregador en memoria.
- **Frase:** Capturamos `api_latency_recorded` porque necesitamos saber qué endpoints se degradan y cuándo, en un VPS de 957 MB compartido con otro servicio, lo que nos permite tomar la decisión de optimizar, cachear (como en la tarea 04) o ampliar el VPS.
- **Entrega:** **stream** — Una latencia sostenida alta en órdenes frena a los operadores ahora; la alerta (p95 > 1000 ms durante 5 ventanas) tiene que llegar en minutos.
- **`userId`:** siempre `null` · **`sessionId`:** siempre `null` (agregado)
- **PII / datos sensibles:** Agregado: sin usuario ni sesión. `requestId` identifica el volcado, no una petición.
- **Allowlist de `properties`:** `route_template`, `http_method`, `status_class`, `window_start`, `window_seconds`, `request_count`, `p50_ms`, `p95_ms`, `max_ms`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `route_template` | string (patrón `^/[a-z0-9_/{}-]*$`) | sí | Plantilla de ruta. |
| `http_method` | string ∈ {`GET`, `POST`, `PUT`, `PATCH`, `DELETE`} | sí | Método. |
| `status_class` | string ∈ {`2xx`, `3xx`, `4xx`, `5xx`} | sí | Clase de estado. |
| `window_start` | string | sí | Inicio de la ventana (UTC, ISO 8601). |
| `window_seconds` | integer = `60` | sí | Duración de la ventana. |
| `request_count` | integer (≥ 1) | sí | Peticiones en la ventana. |
| `p50_ms` | number (≥ 0) | sí | Mediana. |
| `p95_ms` | number (≥ 0) | sí | Percentil 95. |
| `max_ms` | number (≥ 0) | sí | Máximo. |

### 33. `page_load_measured`

- **Clasificación:** oportunidad identificada · **Categoría:** Rendimiento · **Fuente:** `backoffice_web`
- **Se dispara cuando:** Al completar la carga inicial de una página del backoffice (`load` + Navigation Timing / Resource Timing).
- **Punto de instrumentación:** `uis/backoffice/inventory/src/main.ts` y las páginas estáticas.
- **Frase:** Capturamos `page_load_measured` porque necesitamos saber cuánto tarda en abrirse el backoffice en cada sección y si la carga diferida sigue reduciendo el JavaScript inicial, lo que nos permite tomar la decisión de fijar un presupuesto de rendimiento (p75 `load_ms` < 2500) y frenar cambios que lo rompan.
- **Entrega:** **batch** — Presupuesto que se revisa por versión; carga diaria.
- **`userId`:** seudónimo o `null` si no hay sesión iniciada · **`sessionId`:** obligatorio
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `route_section`, `ttfb_ms`, `dom_content_loaded_ms`, `load_ms`, `js_request_count`, `js_transfer_kb`, `navigation_type`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `route_section` | string ∈ {`login`, `register`, `forgot_password`, `reset_password`, `products`, `inbound_order`, `outbound_order`, `order_history`, `profile`, `change_password`, `suppliers`, `incidents`, `incidents_analysis`, `other`} | sí | Sección inicial. |
| `ttfb_ms` | integer (≥ 0) | sí | Tiempo hasta el primer byte. |
| `dom_content_loaded_ms` | integer (≥ 0) | sí | DOMContentLoaded. |
| `load_ms` | integer (≥ 0) | sí | Evento load. |
| `js_request_count` | integer (≥ 0) | sí | Recursos JS solicitados. |
| `js_transfer_kb` | integer (≥ 0) | sí | KiB de JS transferidos. |
| `navigation_type` | string ∈ {`navigate`, `reload`, `back_forward`} | sí | Tipo de navegación. |

### 34. `cache_stats_recorded`

- **Clasificación:** oportunidad identificada · **Categoría:** Rendimiento · **Fuente:** `api`
- **Se dispara cuando:** Cada 5 min, por cada caché registrada en `app/cache.py` (`REGISTRY`), se vuelcan aciertos, fallos e invalidaciones de la ventana.
- **Punto de instrumentación:** `services/api/app/cache.py` (contadores en `TTLCache`) + volcado periódico.
- **Frase:** Capturamos `cache_stats_recorded` porque necesitamos saber si el TTL de 30 s de las cachés de incidencias (tarea 04) acierta lo suficiente para justificarse, lo que nos permite tomar la decisión de ajustar el TTL o retirar una caché que no aporta.
- **Entrega:** **batch** — Ajuste de configuración, mensual. Carga diaria.
- **`userId`:** siempre `null` · **`sessionId`:** siempre `null` (agregado)
- **PII / datos sensibles:** No contiene PII: solo identificadores de catálogo y enumeraciones.
- **Allowlist de `properties`:** `cache_name`, `window_seconds`, `hits`, `misses`, `invalidations`

| Propiedad | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `cache_name` | string ∈ {`incident_list`, `incident_summary`} | sí | Caché. |
| `window_seconds` | integer = `300` | sí | Ventana. |
| `hits` | integer (≥ 0) | sí | Aciertos. |
| `misses` | integer (≥ 0) | sí | Fallos. |
| `invalidations` | integer (≥ 0) | sí | Invalidaciones por escrituras. |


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

**Envío desde el navegador:** cola en memoria que se vacía cada **10 s** o al llegar a **20 eventos**, y siempre en `pagehide` (`sendBeacon`), hacia un endpoint propio del mismo origen (`POST /telemetry/events`, prerrequisito P9). Así no lo bloquean los bloqueadores de terceros y no hace falta CORS extra.

## 10. Datos sensibles, PII y anonimización

| Dato | Dónde existe hoy | Tratamiento en telemetría |
|---|---|---|
| Nombre de la persona que recibe un kit (`assigned_to`) | `inventory_asset_exits` | **Nunca se emite.** Se sustituye por `recipient_type` (cliente, candidato, consultor, agente). |
| Email de usuario | login, registro, recuperación | Nunca en claro. En `user_login_failed`, `account_key` = HMAC-SHA256 con **clave diaria** (rotación cada 24 h, se destruye a las 48 h): cuenta intentos en el día sin identificar a nadie ni unir días. |
| Identidad del usuario autenticado | JWT / `user_uuid` | `userId` seudónimo estable (HMAC con `TELEMETRY_PSEUDONYM_KEY` en el gestor de secretos, nunca en el repo). Para un derecho de supresión se calcula el seudónimo y se borran sus eventos. |
| Dirección IP | petición HTTP | Solo en eventos de seguridad, como `client_ip_key` (HMAC de la red /24 o /48 con la clave diaria). Nunca la IP. |
| Token de restablecimiento | query de `/backoffice/reset-password` | Nunca: `page_viewed` usa `route_section` y no envía URL, query ni `referrer`. |
| Contraseñas, JWT | auth | Nunca, ni su longitud. |
| Nombre, email y notas de proveedores | directorio de proveedores | Solo `supplier_id` y categoría. |
| Título y descripción de incidencias, contenido CSV | incidencias y analizador | Nunca (texto libre que puede nombrar a candidatos o clientes). Solo enumeraciones y conteos. |
| Mensajes de error y stacks | navegador y API | Solo `error_name`/`exception_type` y una huella del mensaje normalizado. El detalle queda en los logs del servidor, unido por `requestId`. |
| User agent completo | navegador | No se captura: basta con `viewport_class` (3 tramos). |

**Pocos usuarios, riesgo de reidentificación.** Cada oficina tiene pocos operadores, así que un `userId` seudónimo cruzado con la oficina puede señalar a una persona. Los paneles de negocio agregan por `office`/`programme_id` y no muestran desgloses por `userId`. Solo el equipo técnico consulta eventos por usuario, para depurar.

## 11. Prerrequisitos en la aplicación (para la tarea de captura)

Diferencias verificadas entre el código de `main` y lo que exige el BRIEFING. La instrumentación no puede empezar sin resolverlas: el esquema ya exige el dato y **no se rellenará con valores inventados**.

| # | Diferencia actual | Cambio necesario |
|---|---|---|
| P1 | Las categorías de producto son `hardware`, `peripherals`, `office_supplies`, `training_materials` (`app/inventory_schemas.py`, check en `inventory_models.py`) | Migrar a `training_kit`, `certification`, `onboarding_equipment`. La correspondencia se decide **producto a producto** con Elena (L&D) y Patricia (RRHH). Por ejemplo, `office_supplies` no tiene equivalente claro. |
| P2 | `inventory_assets` no tiene programa | Añadir `programme_id` (slug) a `Product`. |
| P3 | La orden de entrada no tiene costo unitario | Añadir `unit_cost_minor` (entero, moneda de la oficina) a `InboundOrder`. |
| P4 | El proveedor de la entrada es texto libre (`supplier`) | Enlazarlo al directorio (`supplier_id`). Sin él no hay histórico por proveedor para `kit_cost_variance_detected`. |
| P5 | El mínimo de stock solo existe en el navegador (`LOW_STOCK_THRESHOLD = 5` en `inventory/src/stock.ts`) | Guardar `min_stock` por producto en el servidor (por defecto 5, como hoy). El umbral se evalúa en la API. |
| P6 | `office` se guarda como `Valencia`/`Miami` | Normalizarlo a minúsculas en el emisor; no hace falta migración. |
| P7 | La salida no distingue el tipo de destinatario y `assigned_to` guarda un nombre | Añadir `recipient_type`. `assigned_to` se queda en la base de datos y nunca va a telemetría. |
| P8 | No hay ruta para editar stock: `PUT`/`PATCH` dan 405 por defecto de FastAPI y los campos extra 422 (`extra="forbid"`), sin ningún gancho | Rutas explícitas que respondan igual (405/422) y emitan `direct_stock_edit_rejected`. |
| P9 | No hay `X-Request-Id`/`X-Session-Id` ni endpoint de ingesta | Middleware de correlación en la API, cabeceras en `lib/http.ts` y `POST /telemetry/events`, que valida contra `event-schemas.json` y fija `userId` desde el JWT. |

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
| Pérdida de un evento obligatorio si el proceso cae entre el commit y la emisión | La tarea de pipeline debe usar un **outbox**: escribir el evento en la misma transacción que la orden y publicarlo después. Hasta entonces, la pérdida es posible y queda documentada. Las tablas de órdenes siguen siendo la verdad. |
| Fuga de `TELEMETRY_PSEUDONYM_KEY` (permitiría reidentificar `userId`) | Gestor de secretos, no versionada, rotación con subida mayor de `schemaVersion`. |
| Desfase de reloj en el navegador | Los eventos de negocio y seguridad salen de la API (reloj del servidor). En los del navegador, la ingesta registra además la hora de recepción. |
| Sumar EUR y USD en un panel | `currency` obligatorio en todos los eventos con importes, y regla de agregación por moneda en la tarea de reporte. |
| Esquema que no evoluciona con la app | `schemaVersion` + `check_event_schemas.py` en CI, cuando la instrumentación exista. |
| Categorías migradas mal (P1) | La correspondencia la validan Elena y Patricia antes de emitir; hasta entonces los eventos de inventario no se activan en producción. |
| Bloqueadores de anuncios descartando eventos del navegador | Endpoint del mismo origen (sección 9). Los eventos críticos de negocio se emiten en la API, no en el navegador. |

## 13. Cómo validar este plan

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
