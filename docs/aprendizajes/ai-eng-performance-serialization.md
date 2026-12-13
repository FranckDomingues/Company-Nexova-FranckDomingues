# Auditoría de serialización del backend

- **Qué pedía el reto:**
  - auditar cada endpoint de la API FastAPI y clasificarlo (✅/⚠️/❌);
  - que todos declaren `response_model`;
  - separar esquemas de entrada y salida;
  - listados ligeros;
  - nunca exponer credenciales; en los flujos de auth sin sesión, no reenviar el email;
  - documentarlo todo en `docs/serialization-audit.md`.
- **Qué se hizo y decisiones clave:**
  - Inventario de los 32 endpoints. Estado original: 8 ✅, 18 ⚠️ y 6 ❌. Resultado: 32 ✅.
  - Registro (`POST /users`) → `RegisteredUser` sin email. `/auth/me` mantiene el email propio, con un perfil tipado
    (`ProfileOut`) y sin ids internos.
  - Los esquemas de salida dejaron de heredar de los de entrada (`Supplier`, `AssetResponse`, `Incident`).
  - Listados ligeros: `SupplierListItem` (sin `notes`/`updated_at`) e `IncidentListItem` (sin `description`).
  - Respuestas antes sin tipar → `IncidentSummary`, `IncidentAnalysisResult`, `HealthStatus`. El CSV de exportación y
    los 204 llevan `response_model=None` explícito.
  - `user_uuid` se mantiene en inventario: es un identificador público que el historial muestra, no una credencial.
- **Conceptos clave:**
  - *`response_model` como contrato:* filtra la salida, pero si el handler devuelve el documento crudo, el contrato
    depende de ese filtrado implícito. Es mejor proyectar explícitamente en el handler.
  - *Entrada ≠ salida:* heredar la salida de la entrada arrastra `extra="forbid"` y los validadores, y acopla lo que
    el cliente puede enviar con lo que recibe.
  - *Listado frente a detalle:* el listado lleva solo lo que pinta la tabla; el texto largo va solo en el detalle.
  - *Proyección plana frente a objeto anidado:* `asset_name` y `asset_sku` en el historial, en vez del `Asset` entero.
- **Comandos que conviene recordar:**
  - `uv run pytest -q tests/test_serialization.py`
  - `curl -s localhost:8000/openapi.json | jq '.components.schemas | keys'`
  - recorrer `router.routes` para inventariar rutas
- **Errores que aparecieron y cómo se resolvieron:**
  - Con esta versión de FastAPI, `app.routes` envuelve los routers incluidos (`_IncludedRouter`) → se inventariaron
    recorriendo `module.router.routes`.
  - Dos tests fijaban la forma antigua (perfil con `id`/`user_id`, listado de proveedores con `notes`) → se
    actualizaron, con el motivo comentado.
  - El fake API de los tests de frontend devolvía el email al registrarse → se alineó con `RegisteredUser`.
  - Swagger en headless no expandía las operaciones con un clic → script CDP que reintenta hasta ver "Try it out".
- **Dónde aplicarlo en el futuro:** en cualquier API antes de abrirla a usuarios reales. Empezar por auth, seguir el
  consumidor real de cada ruta y dejar un test que obligue a declarar `response_model` y que busque campos sensibles en
  OpenAPI.
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| Cada endpoint declara `response_model` | `test_every_route_declares_response_model_in_its_decorator` (31 rutas + `/health`) |
| Esquemas de entrada y salida separados | Ningún esquema de salida hereda de uno de entrada; los tests rechazan `id` en POST (422/400) |
| Listados solo con lo necesario | `SupplierListItem`, `IncidentListItem`; tests `*_list_is_lighter_than_detail` |
| Sin hashes ni tokens; auth sin sesión no reenvía email; `/auth/me` sí | `test_no_response_schema_exposes_credentials`, `test_unauthenticated_auth_flows_do_not_echo_email`, `test_auth_me_returns_own_email_and_flat_profile` |
| `docs/serialization-audit.md` con todos los endpoints, estado original y cambios | El documento (32 filas, decisiones de relaciones) |
| Sin regresiones | API: 125 + 7 tests; inventory: typecheck, lint, 142 tests; auth/suppliers: 11 tests; `/docs` probado a mano (capturas) |
