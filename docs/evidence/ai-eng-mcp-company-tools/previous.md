# Ejecución anterior a la auditoría de la rama

Los resultados de esta página son históricos. Véase la [validación actual](README.md).

Todo corrió en local y sin Supabase:

- **API de Nexova.** `uvicorn :8010`. El inventario usaba un PostgreSQL 16 local en Docker (con TLS, porque la API
  exige `sslmode=require`) con los 6 productos de demo de `scripts/seed_demo_inventory.py`. El gestor de incidencias
  usaba un SQLite nuevo en el scratchpad de la sesión.
- **Keycloak 26.8.2.** Realm `nexova` importado de `mcps/company-tools/keycloak/nexova-realm.json`, con credenciales
  aleatorias que nunca se imprimen.
- **Servidor MCP.** Primero con `uv run` en `:8765`, después como imagen Docker en la red del Compose.

| Archivo | Qué demuestra |
|---|---|
| `discovery-tools-list.json` | `tools/list` con un token válido: las 5 tools, con su descripción (scope y errores incluidos), `inputSchema` con enums y límites, `outputSchema` y anotaciones (`readOnlyHint`). Basta para usarlas sin leer el código. |
| `auth-401.txt` | Protected Resource Metadata (recurso, servidor de autorización, scopes) y `401` sin token y con `Basic`, cada uno con su `error` y con `resource_metadata` en `WWW-Authenticate`. |
| `live-check-local.txt` | `scripts/live_check.py` con tokens reales de Keycloak: **23/23**. Cubre el discovery, los 401, el ciclo de vida completo de un ticket (crear → `in_progress` → transición prohibida → `resolved` → consultar → listar con filtros), `INCIDENT_NOT_FOUND`, `VALIDATION_ERROR`, el inventario (listar y consultar), 4 intentos de escritura rechazados con `INVENTORY_WRITE_FORBIDDEN` y los scopes (lector de inventario y agente). |
| `live-check-compose.txt` | Lo mismo contra la **imagen Docker** del servidor y el **Keycloak del `docker-compose.yml`** (`--profile mcp`, emisor público y descubrimiento interno): **23/23**. |
| `api-requests-received.txt` | Lo que recibió la API real: los cambios de estado solo por `PATCH /api/incidents/{id}/status` (ningún `PATCH` genérico), las transiciones prohibidas devuelven `400` y el inventario solo recibió `GET`. Los intentos de escritura no llegaron a la API. |
| `mcp-invocation-log.jsonl` | Una línea por invocación (`tool`, `client_id`, `subject`, `result`, nombres de los argumentos y `duration_ms`) y una por cada `401` rechazado. No aparece ningún token ni ningún valor de los argumentos. |
| `agent-via-mcp.txt` | El agente LangGraph en vivo a través del servidor: obtiene su token (`nexova-agent`, solo `incidents:read`), y `get_incident`/`list_incidents` responden `ok` o `not_found`. Con el servidor caído, `unavailable`. El enrutamiento no cambia: `receive_question → plan_sources → incident_lookup → respond`. El log del servidor muestra `client_id=nexova-agent`. |
| `trace-agent-mcp-run.json` | La traza JSONL de esa corrida (`¿En qué estado está la incidencia 2?`). |
| `startup-guards.txt` | El servidor no arranca si el realm interno anuncia otro emisor, y Keycloak no arranca sin las credenciales de desarrollo. |
| `tests-mcp-server.txt` | `mcps/company-tools`: **35 passed**, con uvicorn real, JWKS local y una API falsa que sigue las reglas reales. |
| `tests-pipelines.txt` | `tests/pipelines`: **192 passed + 1 skipped**, incluidos los evals del agente sobre las trazas grabadas, que no cambian. |
| `tests-api.txt` | `services/api`: **285 passed + 9 skipped**, sin los tests en vivo. Incluye `test_mcp_contract.py`: los enums, las transiciones y los campos del servidor coinciden con los de la API. |

## Un fallo que solo apareció en vivo

En la primera ejecución del agente contra el servidor real, un ticket inexistente salía como `unavailable` («el gestor
no respondió») en vez de `not_found`.

- **Causa.** El error de la tool se lanzaba dentro de la sesión de `langchain-mcp-adapters`, y su *task group* de
  anyio lo envolvía en un `ExceptionGroup`.
- **Corrección.** El error se guarda dentro de la sesión y se lanza al cerrarla.
- **Para que no vuelva.** El servidor falso de los tests (`tests/pipelines/agent_fakes.py`) ahora envuelve las
  excepciones igual que la sesión real. Por eso `api-requests-received.txt` muestra dos ejecuciones del agente.
