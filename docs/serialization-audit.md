# Auditoría de serialización del backend (SER-03)

API auditada: `services/api` (FastAPI, una sola app con 7 routers + `/health`). En total hay **32 endpoints**: 31 en
routers y `/health`.

**Leyenda:**
- ✅ Ya serializado: `response_model` explícito y esquema adecuado.
- ⚠️ Parcialmente serializado: tiene modelo, pero incompleto, con campos de más o mezclado con la entrada.
- ❌ Sin serializar: `dict` u objeto sin tipar.

| Estado original | Endpoints |
|---|---|
| ✅ | 8 |
| ⚠️ | 18 |
| ❌ | 6 |
| **Estado final** | **32 ✅** |

Método: se inventariaron las rutas recorriendo `router.routes` de cada módulo. Para cada endpoint se leyó el handler,
qué devuelve realmente y qué campos lee su consumidor en el frontend (`uis/backoffice/...`). La salida se fijó a esos
campos.

## 1. Autenticación (rutas de mayor riesgo)

| Método | Ruta | Propósito | Estado original | Problema | Cambio aplicado | Final |
|---|---|---|---|---|---|---|
| POST | `/users` | Registro (sin autenticar) | ⚠️ `PublicUser` | **Reenviaba el email**. El handler devolvía el documento TinyDB entero (`hashed_password`, `user_uuid`) y solo lo filtraba `response_model`, de forma implícita. | Nuevo `RegisteredUser` = `id`, `role`, `is_active`, `created_at`. El handler devuelve una proyección explícita. | ✅ |
| POST | `/auth/login` | Emitir JWT | ✅ `TokenResponse` | Solo `access_token` y `token_type`; no reenvía el email. | — | ✅ |
| POST | `/auth/forgot-password` | Pedir enlace de restablecimiento | ✅ `Detail` | Mensaje genérico igual exista o no la cuenta; no reenvía el email. | — | ✅ |
| POST | `/auth/reset-password` | Restablecer con token | ✅ `Detail` | Solo `detail`. | — | ✅ |
| POST | `/auth/change-password` | Cambiar contraseña (Bearer) | ✅ `Detail` | Solo `detail`. | — | ✅ |
| GET | `/auth/me` | Cuenta propia | ⚠️ `CurrentAccount` | `profile: dict` sin tipar: exponía el `id` del documento y `user_id` (clave foránea interna). `role` era `str` libre. | `profile: ProfileOut` (`name`, `phone`, `address`) y `role: Literal[admin, manager, user]`. El **email se mantiene**: es el del propio llamante y la vista de perfil lo muestra. | ✅ |

Payload objetivo de `RegisteredUser`: `{id, role, is_active, created_at}`. El cliente (`NexovaAuth.register`) solo mira
el código 201 y después hace login, así que no se rompe nada.

## 2. Usuarios y perfiles

| Método | Ruta | Propósito | Estado original | Problema | Cambio aplicado | Final |
|---|---|---|---|---|---|---|
| GET | `/users` | Listado (admin) | ✅ `list[PublicUser]` | Ya proyectaba con `_public_user`. | — (esquema compartido, ver decisión) | ✅ |
| GET | `/users/{id}` | Detalle (propio o admin) | ⚠️ `PublicUser` | Devolvía el documento crudo (con `hashed_password` y `user_uuid`) y dependía del filtrado implícito. | Proyección explícita `_public_user()`. | ✅ |
| PUT | `/users/{id}` | Actualizar | ⚠️ `PublicUser` | Igual que el anterior. La entrada `UserUpdate` ya estaba separada. | Proyección explícita. | ✅ |
| DELETE | `/users/{id}` | Borrar | ⚠️ sin declarar | 204 sin cuerpo, pero sin `response_model` declarado. | `response_model=None` explícito (no hay cuerpo). | ✅ |
| GET | `/profiles/me` | Perfil propio | ❌ `dict` | Documento TinyDB crudo: `id`, `user_id`, `name`, `phone`, `address`. | `ProfileOut` (`name`, `phone`, `address`). | ✅ |
| PUT | `/profiles/me` | Editar perfil | ❌ `dict` | Igual; la entrada (`ProfileFields`) ya estaba separada. | `ProfileOut`. | ✅ |

Decisión: `PublicUser` (`id`, `email`, `is_active`, `role`, `created_at`) se comparte entre el listado y el detalle. La
lista de campos encaja con ambos consumidores: son endpoints autenticados, y el administrador necesita el email para
identificar cuentas. Son 5 campos planos, así que un esquema más ligero no ahorraría nada. `user_uuid` y
`hashed_password` nunca salen.

## 3. Proveedores

| Método | Ruta | Propósito | Estado original | Problema | Cambio aplicado | Final |
|---|---|---|---|---|---|---|
| POST | `/suppliers` | Crear | ⚠️ `Supplier` | `Supplier` **heredaba del esquema de entrada** `SupplierInput` (`extra="forbid"` y validadores de entrada aplicados a la salida). | `Supplier` pasa a ser solo de salida, con campos explícitos. Entrada: `SupplierCreate`. | ✅ |
| GET | `/suppliers` | Directorio | ⚠️ `list[Supplier]` | El listado devolvía el detalle completo, con `notes` (texto libre) y `updated_at`, que la tabla no muestra. | Nuevo `SupplierListItem`, sin `notes` ni `updated_at`. | ✅ |
| GET | `/suppliers/{id}` | Detalle | ⚠️ `Supplier` | Herencia de la entrada. | `Supplier` de salida. | ✅ |
| PATCH | `/suppliers/{id}/rate` | Cambiar tarifa | ⚠️ `Supplier` | Herencia de la entrada. Entrada `SupplierRateUpdate` correcta. | `Supplier` de salida. | ✅ |
| PATCH | `/suppliers/{id}/status` | Cambiar estado | ⚠️ `Supplier` | Ídem. Entrada `SupplierStatusUpdate` correcta. | `Supplier` de salida. | ✅ |
| DELETE | `/suppliers/{id}` | Borrar | ⚠️ sin declarar | 204 sin `response_model` declarado. | `response_model=None` explícito. | ✅ |

Campos de `SupplierListItem`, según los que lee `suppliers/supplier-directory.js`: `id`, `name`, `country`, `categories`,
`monthly_rate`, `currency`, `status`, `contract_renewal_date`, `contact_email`.

## 4. Inventario

| Método | Ruta | Propósito | Estado original | Problema | Cambio aplicado | Final |
|---|---|---|---|---|---|---|
| GET | `/inventory/products` | Listado de activos | ⚠️ `list[AssetResponse]` | `AssetResponse` heredaba de `AssetCreate` (entrada). | `AssetResponse` solo de salida y explícito; `current_stock` es calculado, nunca aceptado. | ✅ |
| POST | `/inventory/products` | Crear activo | ⚠️ `AssetResponse` | Ídem. | Ídem. | ✅ |
| GET | `/inventory/products/{id}` | Detalle | ⚠️ `AssetResponse` | Ídem. | Ídem. | ✅ |
| POST | `/inventory/orders/inbound` | Registrar entrada | ✅ `AssetEntryResponse` | Ya separado de `AssetEntryCreate`. | — | ✅ |
| POST | `/inventory/orders/outbound` | Registrar salida | ✅ `AssetExitResponse` | Ya separado de `AssetExitCreate`. | — | ✅ |
| GET | `/inventory/orders` | Historial | ✅ `list[InventoryOrderResponse]` | Ya era una proyección plana. | — | ✅ |

Decisiones sobre relaciones:
- **`/inventory/orders`:** proyección plana. Devuelve `asset_id`, `asset_name` y `asset_sku` en lugar de anidar el
  `Asset` completo, porque el historial solo muestra el nombre y el SKU.
- **`inbound`/`outbound`:** solo el ID relacionado (`asset_id`). El cliente acaba de enviarlo y ya tiene el activo.
- **`/inventory/products`:** el listado y el detalle comparten esquema porque la tabla muestra los 6 campos.
- **`user_uuid`:** se mantiene. Es el identificador público y seudónimo de quien registró el movimiento, la vista de
  historial lo muestra (requisito ORM-07) y no es una credencial. El `id` entero interno del usuario no se expone.

## 5. Incidencias: analizador CSV (`/api/incidents/analyze`)

| Método | Ruta | Propósito | Estado original | Problema | Cambio aplicado | Final |
|---|---|---|---|---|---|---|
| POST | `/api/incidents/analyze` | Analizar un CSV subido | ❌ `dict` | Diccionario sin tipar. | `IncidentAnalysisResult`: `analysis_id`, `total`, `valid`, `invalid`, `metrics`, `notification` (`Literal`). | ✅ |
| GET | `/api/incidents/results/export` | Descargar métricas en CSV | ❌ sin declarar | `StreamingResponse` sin contrato en OpenAPI. | `response_model=None` + `response_class=StreamingResponse` + respuesta `text/csv` documentada. No es JSON. | ✅ |

`metrics` se queda como `dict[str, int | float | str]` tipado. Sus claves las genera `scripts/analyze.py` (por ejemplo,
`status_percentage:OPEN`) y dependen del contenido del CSV, así que no hay un conjunto fijo que modelar como campos.

## 6. Incidencias: gestor (`/api/incidents`)

| Método | Ruta | Propósito | Estado original | Problema | Cambio aplicado | Final |
|---|---|---|---|---|---|---|
| POST | `/api/incidents` | Crear | ⚠️ `Incident` | `Incident` heredaba de `IncidentCreate` (`extra="forbid"` y validadores de entrada). | `Incident` solo de salida y explícito. | ✅ |
| GET | `/api/incidents` | Listado con filtros | ⚠️ `list[Incident]` | Devolvía `description` (texto largo) y `updated_at`, que la tabla no muestra. | Nuevo `IncidentListItem`: `id`, `title`, `category`, `status`, `origin`, `branch`, `created_at`. | ✅ |
| GET | `/api/incidents/summary` | Contadores del panel | ❌ `dict` | Diccionario sin tipar. | `IncidentSummary`: `total` y `by_status`/`by_category`/`by_origin`/`by_branch` como `dict[str, int]`. | ✅ |
| GET | `/api/incidents/{id}` | Detalle | ⚠️ `Incident` | Herencia de la entrada. | `Incident` de salida (incluye `description` y `updated_at`). | ✅ |
| PATCH | `/api/incidents/{id}/status` | Cambiar estado | ⚠️ `Incident` | Herencia de la entrada. Entrada `IncidentStatusUpdate` correcta. | `Incident` de salida. | ✅ |

## 7. Salud

| Método | Ruta | Propósito | Estado original | Cambio aplicado | Final |
|---|---|---|---|---|---|
| GET | `/health` | Healthcheck (Docker/nginx) | ❌ `dict` sin `response_model` | `HealthStatus` (`status`). | ✅ |

## Reglas aplicadas

- **Entrada ≠ salida:** ningún esquema de respuesta hereda de uno de entrada. Las entradas mantienen
  `extra="forbid"` y sus validadores: un `id`, `updated_at` o `current_stock` enviado por el cliente se rechaza con
  422 (o 400 en el gestor de incidencias).
- **Listados más ligeros que el detalle** cuando la vista usa menos campos: proveedores e incidencias.
- **Sin credenciales en ninguna respuesta:** ni `hashed_password`, ni contraseñas, ni tokens internos. La única
  excepción es `access_token` en el login, que es la propia finalidad del endpoint.
- **Proyecciones explícitas en el handler:** además del `response_model`, el handler ya no devuelve documentos crudos
  confiando en el filtrado de FastAPI.

## Verificación

- `services/api/tests/test_serialization.py` (7 tests nuevos):
  - las 31 rutas de routers y `/health` declaran `response_model=` en su decorador;
  - ningún esquema de respuesta alcanzable en OpenAPI contiene `password`, `hashed_password`, `token`…;
  - registro, login, forgot y reset no reenvían el email; `/auth/me` sí devuelve el email propio;
  - los listados de proveedores e incidencias son más ligeros que el detalle, y la entrada rechaza campos del servidor.
- Tests existentes: 125 pasan. Se actualizaron 2 aserciones que fijaban la forma antigua (perfil con `id`/`user_id` y
  listado de proveedores con `notes`), con su motivo comentado.
- Frontend, tipos y fake API alineados con el nuevo contrato:
  - inventory: typecheck, lint y 142 tests;
  - auth/suppliers: 11 tests.
- Comprobación manual en `/docs` ("Try it out → Execute") de `POST /users`, `POST /auth/forgot-password` y
  `GET /api/incidents`: capturas en `docs/evidence/ai-eng-performance-serialization/`. Además, con `curl` se comparó
  la respuesta real de 9 endpoints con las propiedades de su esquema en `openapi.json` (todas coinciden).
