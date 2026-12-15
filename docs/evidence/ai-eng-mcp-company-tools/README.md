# Tarea 23 · Servidor MCP de Nexova

**PASS · 9/9 criterios de evaluación de MCP** al 15 de diciembre de 2026 (Nueva York). Las trazas registran la hora UTC.
La rama `feat/ai-eng-mcp-company-tools` amplía el trabajo remoto de `01d9db5` sobre `2582981` ([PR #34](https://github.com/FranckDomingues/Company-Nexova-FranckDomingues/pull/34)).
Se conserva la rama asignada por el proyecto en lugar del nombre de ejemplo `feature/mcp-oauth-tools`.

[Enunciado revisado](https://github.com/4GeeksAcademy/ai-engineering-syllabus/blob/97e860a0bce239087ad26d065eaf3696c2d5bded/content/projects/ai-eng-mcp-company-tools/README.es.md) ·
[Transporte, permisos, errores y ejecución](../../../mcps/company-tools/README.md) ·
[Resultados anteriores a esta revisión](previous.md)

## Matriz de cumplimiento

La columna «Tareas» numera las 14 casillas de «Qué debes hacer» en orden. La primera columna sigue las nueve de «Qué vamos a evaluar».

| # | Estado | Tareas | Comprobación y evidencia |
|---|---|---|---|
| 1 | PASS | 1, 2 | FastMCP en Python bajo [mcps/](../../../mcps/company-tools/company_tools/server.py). El cliente MCP real inicializó, descubrió cinco herramientas y completó 23/23 comprobaciones tanto en [local](validation/live.txt) como en [Docker](validation/docker-live.txt). |
| 2 | PASS | 2, 6, 7 | [MCP Auth](../../../mcps/company-tools/company_tools/auth.py) publica Protected Resource Metadata y valida el JWT con OIDC y JWKS de Keycloak. Sin token y con token inválido, tanto listar como invocar dio [401 con challenge](validation/rejections.json). Los permisos se comprueban por herramienta sobre el AuthInfo validado. |
| 3 | PASS | 3 | [API real](validation/api.txt) y [ciclo de vida](validation/live.txt). Alta, cambio a in_progress, vuelta a open rechazada, resolución, consulta y filtro. Solo PATCH /api/incidents/{id}/status. [Contrato de campos y enums](../../../services/api/tests/test_mcp_contract.py). |
| 4 | PASS | 4, 11 | [query_inventory](validation/live.txt) devuelve tres productos de Miami y permite consultar por ID. create, update, delete y adjust_stock dan INVENTORY_WRITE_FORBIDDEN. A la [API](validation/api.txt) solo llegaron GET de inventario. [Regresión de changes vacío](../../../mcps/company-tools/tests/test_server.py). |
| 5 | PASS | 5 | [tools/list](validation/schemas.json) expone nombres, descripciones, scopes, restricciones, inputSchema, outputSchema y anotaciones de las cinco herramientas. |
| 6 | PASS | 7, 8 | [401](validation/rejections.json) en HTTP. Con identidad válida, [AUTHZ_INSUFFICIENT_SCOPE y VALIDATION_ERROR](validation/calls.jsonl) en MCP con isError. El lector no puede crear tickets y el agente no puede cambiar estados ni leer inventario. [Mensajes y códigos](../../../mcps/company-tools/company_tools/errors.py). |
| 7 | PASS | 9 | [Registro por invocación](validation/calls.jsonl) con herramienta, cliente, resultado, duración y nombres de parámetros. Incluye rechazos y llamadas de nexova-agent. |
| 8 | PASS | 12, 13, 14 | [McpIncidentsTool](../../../services/agent/tools/incidents.py) usa langchain-mcp-adapters y solo las dos lecturas. [Pruebas contra acceso directo](../../../tests/pipelines/test_agent_tools.py). Trazas reales de [un ticket](validation/ticket.json), [lista](validation/list.json), [inexistente](validation/absent.json), [RAG](validation/rag.json) y [ruta mixta](validation/mixed.json). |
| 9 | PASS | 10 | [MCP Playground autoalojado](playground/discovery.png) sobre URL pública de Codespaces. [Cinco flujos](playground/calls.json) verificados. La web alojada por el autor devolvía 402. |

## Arquitectura y revisión

Streamable HTTP permite que el agente y un cliente remoto compartan una URL y que cada petición lleve su propio bearer.
La respuesta sin estado evita asociar a un cliente los permisos de otro. Un proceso hijo por stdio no proporciona la URL remota requerida.
El servidor usa `mcpauth` en modo resource server, sin los helpers de autenticación de FastMCP.
La identidad del agente tiene únicamente `incidents:read`. La validación del token precede al acceso al catálogo.
El inventario dispone solo de métodos GET en el cliente de la API y rechaza explícitamente las escrituras.

En esta revisión se corrigieron la caché del token del agente, la anotación de tipo de su constructor,
el tratamiento de `changes: {}` del formulario y la herencia de secretos de Keycloak en Compose.
Se comprobó la configuración resuelta de Compose con credenciales de demo y la imagen del servidor con usuario `65534:65534`.
El script del Codespace requiere uv y se comprobó con `bash -n`. Se ejecutó en Codespaces con datos sintéticos.

## Pruebas y alcance

[Salida resumida de pytest](validation/pytest.txt). Las dos últimas columnas son errores y omisiones de cada ejecución.

| Entorno | Pasaron | Fallaron | Omitidas |
|---|---:|---:|---:|
| MCP | 36 | 0 | 0 |
| API | 285 | 0 | 9 |
| Pipelines | 193 | 0 | 1 |
| Forecast con scikit-learn | 16 | 0 | 0 |
| Telemetría con PostgreSQL local | 5 | 0 | 0 |
| Pipeline con PostgreSQL local y Prefect | 4 | 0 | 0 |

**524 casos distintos aprobados**, 539 ejecuciones aprobadas contando 15 repeticiones de forecast.
Las 10 omisiones iniciales pasaron en los entornos específicos. Los 9 subtests de API se contabilizan por separado.
Se excluyeron expresamente los dos archivos de pruebas externas de inventario y Resend. No cuentan como omitidos.
Prefect emitió un error de logging al detener el servidor temporal después de las cuatro pruebas aprobadas (salida 0).
Las pruebas de cliente y los ensayos de modelos se informan aparte.

## Reproducción

Usar un clon limpio de desarrollo, bases desechables y un terminal sin variables de producción. Desde la raíz, con los entornos del proyecto preparados según sus README, ejecutar las suites siguientes.

```bash
(cd mcps/company-tools && uv sync --frozen && .venv/bin/python -m pytest -q -rs)
(cd services/api && uv sync --frozen && .venv/bin/python -m pytest -q -rs --ignore=tests/test_inventory_postgres.py --ignore=tests/test_resend_live.py)
data/pipelines/.venv/bin/python -m pytest tests/pipelines -q -rs
scripts/.venv-forecast/bin/python -m pytest tests/pipelines/test_sales_forecasting.py -q -rs
```

Para los dos módulos opcionales de PostgreSQL, apuntar `TELEMETRY_PG_LOCAL_URL`, `PIPELINE_PG_LOCAL_URL` y `DATABASE_URL` a una base de regresión en 127.0.0.1 con TLS.
Preparar las tablas de inventario con `seed_demo_inventory.py` y aplicar `infra/migrations/0003_telemetry_events.sql` y `0005_reporting_schema.sql` en esa base. Desde `services/api` ejecutar lo siguiente.

```bash
.venv/bin/python -m pytest -q -rs tests/test_telemetry_postgres_local.py
uv run --offline --frozen --with 'prefect==3.9.8' python -m pytest -q -rs tests/test_pipeline_postgres_local.py
```

El segundo comando presupone que Prefect ya está en la caché de uv. Para las pruebas integradas usar otra base PostgreSQL 16 local con TLS, inventario de demo y un Qdrant vacío en 16333.
La ejecución utilizó Keycloak 26.8.2 en 18080, API en 18010, MCP en 18765 y, en una segunda pasada, la imagen Docker en 18766 con una API independiente en 18011.
La imagen se construye con `docker build -t nexova-mcp:check mcps/company-tools`. Véase el [perfil mcp](../../../docker-compose.yml) para las direcciones internas, el emisor público y el JWKS.

Para reproducir la pasada local desde la raíz, disponer de Ollama en 127.0.0.1:11434 con embeddinggemma y qwen3.5:9b instalados.
[El adaptador de prueba](validation/ollama_local.py) traduce el esquema al formato nativo de Ollama y desactiva el razonamiento extendido. Conserva los mensajes y las respuestas. Solo escucha en loopback.
Definir antes `DATABASE_URL` con la URL local de demo. Los siguientes comandos crean credenciales efímeras y un usuario sintético. Ejecutar una sola vez por entorno vacío.

```bash
export D="$(mktemp -d)" V="$PWD/docs/evidence/ai-eng-mcp-company-tools/validation"
export PYTHON_DOTENV_DISABLED=1 RAG_ENV_FILE=/dev/null
export SUPPLIER_DB_PATH="$D/demo.json" INCIDENTS_DATABASE_URL="sqlite:///$D/demo.sqlite3"
export AGENT_TRACE_PATH="$D/trace.jsonl" AGENT_MEMORY_DB="$D/memory.db" AGENT_MEMORY=on
export JWT_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
printf '%s\n' '{"users":{"1":{"id":1,"user_uuid":"00000000-0000-4000-8000-000000000001","role":"manager","is_active":true}}}' > "$SUPPLIER_DB_PATH"
export MCP_SERVER_URL=http://127.0.0.1:18765/mcp NEXOVA_API_URL=http://127.0.0.1:18010
export MCP_PORT=18765 KEYCLOAK_PORT=18080 MCP_RESOURCE_URL=http://localhost:18765/mcp
export KC_HOSTNAME=http://localhost:18080 OAUTH_ISSUER=http://localhost:18080/realms/nexova
ENV_FILE="$D/creds" sh mcps/company-tools/scripts/dev-secrets.sh
set -a
. "$D/creds"
set +a
docker compose -p nx23demo --profile mcp up -d --wait keycloak
export LLM_BASE_URL=http://127.0.0.1:18041/v1 LLM_API_KEY=ollama QDRANT_URL=http://127.0.0.1:16333
export EMBEDDING_MODEL=embeddinggemma GENERATION_MODEL=qwen3.5:9b
python3 "$V/ollama_local.py" & bridge=$!
(cd services/api && .venv/bin/python ../../mcps/company-tools/scripts/seed_demo_inventory.py)
services/api/.venv/bin/python data/process/rag.py
(cd services/api && unset KC_BOOTSTRAP_ADMIN_PASSWORD KC_TESTER_CLIENT_SECRET KC_READER_CLIENT_SECRET KC_DEMO_USER_PASSWORD && exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 18010) & api=$!
(cd mcps/company-tools && exec .venv/bin/python -m company_tools.server) & server=$!
# Esperar HTTP 200 en /health de la API y del servidor MCP
(cd mcps/company-tools && .venv/bin/python scripts/live_check.py --mcp "$MCP_SERVER_URL" --issuer "$OAUTH_ISSUER")
(cd services/api && PYTHONPATH=. .venv/bin/python "$V/turns.py")
kill "$server" "$api" "$bridge"
docker compose -p nx23demo --profile mcp down
```

Eliminar el entorno privado de prueba tras revisar la salida. Conservar únicamente trazas depuradas. Los identificadores y las respuestas del modelo pueden variar.

## Prueba desde MCP Playground con la URL pública de Codespaces

El sitio [mcpplayground.tech](https://www.mcpplayground.tech/playground) devolvió HTTP 402 y
`DEPLOYMENT_DISABLED` con y sin www. Se ejecutó el [cliente original de MCP Playground](https://github.com/sameenchand/mcp-playground/tree/92eaeefcf9798e7d11dbfde253b3cdc693c9b482)
sin modificar su código, en Chromium y con su interfaz Next.js alojada en el Mac. El servidor de Nexova
se ejecutó en GitHub Codespaces. La dirección introducida en Playground fue la URL pública HTTPS de GitHub.
Las URLs temporales de los registros dejan de funcionar tras eliminar el entorno.

1. En un Codespace personal en blanco de dos núcleos, clonar la rama de Nexova y comprobar el commit `954bfd1`.
   Se eligió la cuota personal porque GitHub asignaba el coste del fork a 4GeeksAcademy.
2. Con Docker, Python y uv en PATH, comprobar que CODESPACE_NAME corresponde al entorno.
   Ejecutar `bash mcps/company-tools/scripts/codespace-demo.sh up` en la raíz del clon.
   Verificar /health en 8000 y 8765 y el realm nexova en 8080. Reenviar 8765 y cambiarlo a público solo para la prueba.
3. En el clon de Playground, ejecutar `pnpm install --frozen-lockfile --ignore-scripts` y
   `NODE_PATH="$PWD/node_modules/.pnpm/node_modules" pnpm dev --hostname 127.0.0.1 --port 18323`.
   Obtener en el Codespace un bearer efímero de Keycloak con client credentials del cliente de demo nexova-mcp-tester.
   Mantener 8080 y la API privados. En Connect, pegar la URL reenviada acabada en /mcp, añadir Authorization y pulsar Inspect.
4. Abrir las herramientas en Playground. Introducir los argumentos del registro y ejecutar Run.
   La automatización usó enlaces de Playground con los argumentos de demo precargados. El primer intento automático devolvió 401.
   Retry desde la interfaz autenticada permitió ejecutar las llamadas. Respetar el límite de diez ejecuciones por minuto del cliente.
5. Devolver 8765 a privado y eliminar el Codespace. Las capturas no muestran el valor de Authorization.

### Resultados del 15 de diciembre de 2026

- [Discovery](playground/discovery.png) y [catálogo](playground/catalog.json) con las cinco herramientas.
- [Alta del ticket 3](playground/create.png), [cambio a in_progress](playground/in_progress.png),
  [consulta por ID](playground/get.png) y [listado filtrado](playground/list.png) con el ticket 3.
- [Inventario de Miami](playground/inventory.png) con tres productos. [Peticiones y resultados de Playground](playground/calls.json) sin cabeceras.
- El [primer intento](playground/pre-fix.json) detectó que el formulario añade `changes: {}` a una lectura.
  El servidor ahora ignora el objeto vacío solo en lecturas. Toda acción de escritura o campo de cambio provoca rechazo.
  [36 pruebas MCP](playground/test.log) y [23/23 comprobaciones sobre ambas URL públicas](playground/public-check.txt)
  con el cliente Python, incluidas cuatro escrituras denegadas. Para esta última prueba se publicó también el emisor en 8080.
  Una ejecución previa con el emisor interno dio 22/23 por comparar su dirección privada con la pública anunciada.
- El código probado fue `954bfd1` con la corrección de server.py de esta PR. SHA-256 del archivo en Mac y Codespaces
  `6ca52a60d0bcde633a905bff882979ed5e26aa8f8afed65d0116e61e709bb504`.
- El primer entorno alcanzó el límite de solicitudes de Playground (429) y expiró durante una pausa.
  Se configuró apagado tras 10 minutos inactivo y retención de una hora. Se desconoce su tiempo activo exacto.
  El segundo existió de 12:33:22 a 12:39:07 UTC (5 min 45 s). Se comprobaron los dos puertos privados y la lista final de Codespaces vacía.
  El aviso al tech lead permanece en borrador. La fusión está pendiente de aprobación.

## Grafo de la integración con memoria activa

El [grafo de LangGraph](../../../services/agent/graph.py) decide cuándo consultar el gestor de incidencias.
Las flechas discontinuas indican dependencias. Las flechas continuas representan las transiciones del agente.

```mermaid
flowchart TD
  Q[receive_question] -->|válida| P[resolve_pending]
  Q -->|rechazada| E([Fin])
  P -->|decisión resuelta| A[respond]
  P -->|continuar| S[plan_sources]
  P -.-> M[(SQLite de memoria)]
  S -->|tickets| I[incident_lookup]
  S -->|conocimiento| R[retrieve]
  I -->|solo tickets| A
  I -->|pregunta mixta| R
  I -.-> C[langchain-mcp-adapters]
  C -.->|token de lectura| K[Keycloak]
  C -.->|Streamable HTTP| T[FastMCP + MCP Auth]
  T -.->|get_incident y list_incidents| API[API de incidencias]
  R -.-> V[(Qdrant)]
  R --> H[recall_memory]
  H -.-> M
  H -->|sin contexto| N[no_context]
  H -->|con contexto| G[generate]
  G -->|propuesta| B[propose_memory]
  B -.->|pendiente| M
  G -->|sin propuesta| A
  B --> A
  N --> A
  A --> E
```

Comparar la [consulta de un ticket](validation/ticket.json), la [pregunta mixta con memoria](validation/recall.json)
y la [confirmación de una propuesta](validation/approve.json). El agente no recibe permisos para modificar incidencias ni consultar inventario.

## Revisión de memoria de la tarea 24

El [enunciado de memoria](https://github.com/4GeeksAcademy/ai-engineering-syllabus/blob/97e860a0bce239087ad26d065eaf3696c2d5bded/content/projects/ai-eng-milestone-agentic-engineering/README.es.md)
presupone el mismo agente con MCP. La [matriz original](../ai-eng-milestone-agentic-engineering/README.md) documenta los 11 criterios en la PR #34.
La [arquitectura y las decisiones](../../agent/memory-design.md) cubren almacenamiento independiente, interfaz explícita, consolidación y política del briefing.
Los [ciclos originales](../ai-eng-milestone-agentic-engineering/live-cycles.txt) cubren tres ejemplos de cada clase, propuesta en conversación, decisión explícita, rechazo por defecto, auditoría y los dos ciclos completos.
El almacenamiento y la política se mantienen sin cambios. Las pruebas de memoria están incluidas en pipelines.

En esta rama, con [14 fragmentos indexados](validation/index.txt) y [usuario sintético](validation/turns.py), la [propuesta R24](validation/proposal.json)
quedó pendiente hasta la [aprobación](validation/approve.json). En [otra conversación](validation/recall.json)
el agente obtuvo el estado del ticket 1 por MCP y combinó RAG con la nota aprobada para responder cómo resolver R24.
La [segunda propuesta](validation/second.json) se [rechazó](validation/reject.json) y el conjunto de IDs activos se mantuvo igual.
La API se reinició entre la recuperación y el segundo patrón, conservando el mismo SQLite. Las [respuestas](validation/turns.txt) y los eventos proceden de la API real. Las trazas omiten entradas duplicadas y checkpoints.

**Limitaciones observadas.** La generación local es sensible al modelo y a la redacción. GPT-OSS 20B y Qwen 3.5 9B con razonamiento superaron el tiempo de espera.
Qwen 2.5 Coder 14B no propuso una corrección. Con el adaptador de Ollama, Qwen 3.5 9B omitió a veces la cita textual del SLA aunque la traza muestra el documento y la respuesta de ocho semanas.
También dejó sin propuesta [una corrección de soporte](validation/no-proposal.json) y [una preferencia de cliente](validation/no-preference.json).
Su texto puede insinuar una escritura prematura. El guion comprueba el estado real del store antes de aprobar, el origen del documento en la traza y la persistencia después de rechazar.
**Repetición del guion completo · FAIL.** En cuatro repeticiones con bases nuevas, incluida una reformulación y pruebas con semillas fijas, las cinco consultas iniciales pasaron y el turno 6 [devolvió una propuesta nula](validation/retry-null.json).
El guion se detuvo al comprobarla. El archivo turns.txt recoge los dos tramos verificados arriba, no una ejecución ininterrumpida.
El registro calls.jsonl incluye las 18 llamadas de live_check y las invocaciones de los distintos ensayos del agente. Se eliminó el identificador de sujeto.
La clasificación de los seis ejemplos originales con este modelo queda sin certificar.
La PR #34 se fusionó desde `feat/ai-eng-milestone-agentic-engineering`, según la convención del proyecto, distinta del nombre literal `feature/agent-memory` del enunciado.
Para presentar ambos hitos juntos falta llevar MCP a main.

## Control documental previo al commit

Aplicación del protocolo de `.agents/skills/milestone-audit/SKILL.md` a los documentos del proyecto.
HEAD inspeccionados `01d9db5` y `954bfd1`, main `2582981`, rama `feat/ai-eng-mcp-company-tools`.
La rama histórica de ese control era `feature/agent-memory-bank`. El alcance actual incluye el código solicitado de MCP.

| Criterio | Estado | Ruta | Observación |
|---|---|---|---|
| Contexto | PASS | BRIEFING.md y memory-bank/ | Valencia y Miami, decisiones técnicas, avances y siguiente paso. |
| Protocolo | PASS | AGENTS.md | Lectura inicial, seis pasos ordenados y rutas protegidas. |
| Regla | PASS | .agents/rules/repository-guardrails.md | alwaysApply. |
| Skill | PASS | .agents/skills/milestone-audit/SKILL.md | Objetivo único, entradas y criterios verificables. |
| Ubicación | PASS | memory-bank/techContext.md | uis/website, uis/backoffice y services se mantienen. MCP bajo mcps/. |

Control documental 5/5. El README raíz heredado conserva una discrepancia geográfica conocida, fuera de esta entrega.
Revisión de alcance con `git status --short`, `git diff main...HEAD --name-only`, `git diff --check` y `git diff --cached --check`.
