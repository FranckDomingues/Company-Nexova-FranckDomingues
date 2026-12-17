# mcps/company-tools — Servidor MCP con las herramientas de Nexova (tarea 23)

Expone el **gestor de incidencias** y el **inventario** de la API de Nexova (`services/api`) como tools MCP, para que
cualquier agente o cliente MCP los use con un token OAuth y sin contexto humano adicional. El agente LangGraph de
`services/agent` es su primer cliente. **Solo en desarrollo**: no se despliega en el VPS.

```
cliente MCP ──Bearer JWT──► company-tools (FastMCP, Streamable HTTP, /mcp) ──HTTP──► API de Nexova
  │  (agente, Playground)        │ MCP Auth: valida firma, iss, aud, caducidad          ├─ /api/incidents…
  │                              │ scopes por tool · log JSON por invocación            └─ GET /inventory/products…
  └──client credentials / PKCE──► Keycloak 26 (realm nexova, local)
```

## Transporte: Streamable HTTP (sin estado)

- **Por qué no stdio.** stdio solo sirve a un proceso hijo en la misma máquina. El servidor tiene que atender a la vez
  al agente (dentro de la API) y a clientes remotos, como MCP Playground, a través de una URL pública.
- **Por qué Streamable HTTP.** La especificación de autorización de MCP solo define OAuth para los transportes HTTP:
  token bearer en cada petición, respuesta `401` con `WWW-Authenticate` y Protected Resource Metadata (RFC 9728). Es
  además el transporte que usan Playground y `langchain-mcp-adapters` (`streamable_http`). SSE está deprecado.
- **Por qué sin estado** (`stateless_http=True`, respuestas JSON). Cada petición se autentica con su propio token, así
  que cada llamada a una tool ve la identidad y los scopes de esa misma petición, sin sesiones que se mezclen. Se
  puede escalar sin afinidad de sesión. Este servidor no necesita *streaming* ni notificaciones del servidor.

## Tools

Todas se descubren con `tools/list`. Cada una trae su descripción (incluye el scope y los errores), un esquema de
entrada JSON Schema con enums y límites, y un esquema de salida (`outputSchema`, con `structuredContent` en la
respuesta). Los nombres de campos y los valores de dominio son los de la API: `category`, `status`, `origin`,
`branch` y los `id` del gestor; `category`, `office` y `currency` en el inventario.

| Tool | Scope | Llama a | Qué hace |
|---|---|---|---|
| `get_incident` | `incidents:read` | `GET /api/incidents/{id}` | Un ticket, con `allowed_next_status` según el ciclo de vida |
| `list_incidents` | `incidents:read` | `GET /api/incidents?status&category&origin&branch` | Tickets, del más reciente al más antiguo, con `total_matches` |
| `create_incident` | `incidents:write` | `POST /api/incidents` | Abre un ticket (nace en `open`) |
| `update_incident_status` | `incidents:write` | `PATCH /api/incidents/{id}/status` | Cambia el estado **solo** por el endpoint de ciclo de vida: `open → in_progress / discarded`, `in_progress → resolved / discarded`; `resolved` y `discarded` son finales. No existe ningún `PATCH` genérico. |
| `query_inventory` | `inventory:read` | `GET /inventory/products[/{id}]` | Solo lectura (`readOnlyHint`): `action` `list` o `get`, con filtros `asset_id`, `sku`, `office`, `category` y `below_min_stock`. Cualquier escritura se rechaza (ver más abajo). |

**Escrituras en el inventario.** El esquema acepta `action` = `create`, `update`, `delete` o `adjust_stock` y el campo
`changes`. En consultas, Playground envía `changes: {}` al dejar el campo vacío. El servidor acepta ese valor y rechaza cualquier campo de cambio, incluso si su valor es cero. Así el intento llega al servidor y se rechaza de forma explícita, en vez de desaparecer en silencio: la
respuesta es `isError=true` con `INVENTORY_WRITE_FORBIDDEN`, el motivo y lo que sí se puede hacer. La API no recibe
ninguna petición: el servidor solo tiene clientes `GET` para el inventario. Una tool de escritura inventada
(`update_inventory`, etc.) no existe en el discovery y falla como tool desconocida.

## Autenticación y autorización (MCP Auth)

- **MCP Auth en modo resource server** (`mcpauth` 0.2.0b1, fijado a esa beta porque es la primera versión con este
  modo). No se usa la capa de auth integrada de FastMCP.
  - `GET /.well-known/oauth-protected-resource/mcp` publica el recurso, el servidor de autorización y los scopes.
  - `bearer_auth_middleware("jwt")` protege `/mcp` entero: `initialize`, `tools/list` y `tools/call`. Valida la firma
    con el JWKS de Keycloak, `iss`, `aud` (la URL pública de este servidor, `MCP_RESOURCE_URL`) y la caducidad. Sin un
    token válido no se puede ni listar tools.
- **Mínimo privilegio, por tool.**
  - El `required_scopes` del middleware exigiría el mismo scope a todas las tools. Por eso el middleware solo
    autentica, y cada tool exige su propio scope (`auth.TOOL_SCOPES`) leyendo el `AuthInfo` que MCP Auth validó para
    esa misma petición.
  - Las tools solo tienen los clientes HTTP que necesitan: el de inventario solo hace `GET`.
- **Keycloak local** (`keycloak/nexova-realm.json`, sin cuentas externas). Los secretos son marcadores `${…}` que se
  resuelven al importar el realm.

  | Cliente | Tipo | Scopes | Para qué |
  |---|---|---|---|
  | `nexova-agent` | confidencial, client credentials | `incidents:read` | El agente LangGraph: solo consulta tickets |
  | `nexova-mcp-tester` | confidencial, client credentials | los tres | Pruebas completas y Playground con token pegado |
  | `nexova-inventory-reader` | confidencial, client credentials | `inventory:read` | Demostrar el rechazo por scope |
  | `mcp-playground` | público, authorization code + PKCE S256 | opcionales | Playground con OAuth (usuario `demo-support`) |

  Compose excluye las credenciales administrativas y de demo de la API, la web y el worker. De esas credenciales solo la API recibe la del agente.

  El *audience mapper* añade `MCP_RESOURCE_URL` al `aud` de todos los tokens del realm.

## Códigos de error

Cada fallo tiene un código propio. Ninguno es un "error" genérico.

| Capa | Respuesta | Código | Cuándo |
|---|---|---|---|
| Autenticación (HTTP) | `401` + `WWW-Authenticate: Bearer error=…, resource_metadata=…` | `missing_auth_header` | Falta `Authorization` |
| | | `invalid_auth_header_format` | No es `Bearer <token>` (p. ej. `Basic`) |
| | | `invalid_token` | Firma incorrecta, caducado, mal formado o clave desconocida |
| | | `invalid_issuer` | Token de otro servidor de autorización |
| | | `invalid_audience` | Token emitido para otro recurso |
| Autorización (tool) | `isError=true`, JSON `{error_code, message, tool, …}` | `AUTHZ_INSUFFICIENT_SCOPE` | Token válido sin el scope de la tool (incluye `required_scope` y `granted_scopes`) |
| Validación (tool) | ídem | `VALIDATION_ERROR` | Los argumentos no cumplen el esquema (incluye `fields`) |
| Regla de negocio | ídem | `INVENTORY_WRITE_FORBIDDEN` | Cualquier intento de escritura en el inventario |
| | | `INVALID_STATUS_TRANSITION` | El ciclo de vida no permite ese cambio (incluye `allowed_next_status`) |
| | | `INCIDENT_NOT_FOUND`, `INVENTORY_ITEM_NOT_FOUND` | El id o el SKU no existen |
| API de Nexova | ídem | `UPSTREAM_UNAVAILABLE` / `UPSTREAM_ERROR` | La API no responde (timeout, conexión, 5xx) o responde algo inesperado |

La autorización viaja dentro de MCP (`isError`) y no como `403` HTTP. El motivo: con un mismo token, unas tools están
permitidas y otras no, y el cliente tiene que poder seguir usando la sesión.

## Logs

- `nexova.mcp.invocations`: una línea JSON por llamada a una tool, con `tool`, `client_id` (el `azp` del token),
  `subject`, `result` (`ok` o el código de error), los **nombres** de los argumentos (nunca sus valores) y
  `duration_ms`.
- `nexova.mcp.access`: una línea por petición rechazada con `401`, con el `WWW-Authenticate`. Nunca se registra el
  token.

```json
{"event": "tool_call", "tool": "update_incident_status", "client_id": "nexova-mcp-tester", "subject": "e7988f17-…", "result": "INVALID_STATUS_TRANSITION", "arguments": ["incident_id", "status"], "detail": null, "duration_ms": 5.3}
```

## Ejecutar

```bash
sh mcps/company-tools/scripts/dev-secrets.sh           # una vez: credenciales aleatorias en .env (no se imprimen)
docker compose --profile mcp up -d                     # + keycloak :8080 y mcp-company-tools :8765
```

Sin Docker para el servidor (por ejemplo, contra la API en `:8000`):

```bash
cd mcps/company-tools && uv sync
NEXOVA_API_URL=http://127.0.0.1:8000 uv run python -m company_tools.server     # http://localhost:8765/mcp
```

| Variable | Por defecto | Qué es |
|---|---|---|
| `NEXOVA_API_URL` | `http://127.0.0.1:8000` | API de Nexova |
| `OAUTH_ISSUER` | `http://localhost:8080/realms/nexova` | Emisor (`iss`) de los tokens |
| `OAUTH_DISCOVERY_URL` | — | El mismo realm en una dirección interna (Compose: `http://keycloak:8080/…`). El documento debe anunciar `OAUTH_ISSUER`; si no, el servidor no arranca. |
| `MCP_RESOURCE_URL` | `http://localhost:8765/mcp` | URL pública del servidor (= `aud` de los tokens) |
| `MCP_HOST` / `MCP_PORT` | `127.0.0.1` / `8765` | Escucha |
| `NEXOVA_API_TIMEOUT_SECONDS` | `5` | Timeout hacia la API |
| `MCP_CORS_ORIGINS` / `MCP_ALLOWED_HOSTS` | `*` / sin comprobación | CORS (auth por bearer, sin cookies) y comprobación de `Host` |

El proceso MCP no necesita secretos de cliente. El documento de descubrimiento y el JWKS son públicos, y los tokens llegan en cada
petición.

## Pruebas

```bash
cd mcps/company-tools && uv run pytest          # 36 tests: uvicorn real + JWKS local + API falsa con sus reglas
set -a; . ../../.env; set +a                    # secretos de los clientes de demo (desde dev-secrets.sh)
uv run python scripts/live_check.py             # 23 comprobaciones contra el stack real (crea un ticket de demo)
```

`services/api/tests/test_mcp_contract.py` comprueba que los modelos de este servidor coinciden con los de la API:
enums, transiciones de estado y campos.

- **Datos de demo del inventario.** `scripts/seed_demo_inventory.py` (se ejecuta desde `services/api` con `uv run`)
  crea 6 productos en un PostgreSQL **local**. Se niega a escribir en un host que no sea local.
- **Prueba en GitHub Codespaces.** `scripts/codespace-demo.sh up` levanta PostgreSQL con los datos de demo, Keycloak
  (Compose), la API y el servidor, con credenciales aleatorias guardadas fuera del repo. Los puertos solo se hacen
  públicos durante la prueba en MCP Playground.

La evidencia está en [`docs/evidence/ai-eng-mcp-company-tools/`](../../docs/evidence/ai-eng-mcp-company-tools/).
