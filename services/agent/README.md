# services/agent — Agente de soporte con LangGraph, MCP, memoria y harness (21–25)

El RAG de la tarea 20 (`data/pipelines/rag.py`) convertido en un grafo explícito y trazable. **Solo en local**: la
imagen de producción no copia `services/agent/` y el VPS no lo ejecuta.

```
START → receive_question ─(rejected)──────────────────────────────────────────► END
              │ (valid)
          plan_sources ─(knowledge)──────────► retrieve ─(no_context)─► no_context ─┐
              │ (incidents)                       ▲   │ (has_context)                │
          incident_lookup ─(knowledge: mixta)─────┘   └─► generate ─────────────────┼─► respond ─► END
              └─(respond: solo ticket) ─────────────────────────────────────────────┘
```

| Archivo | Qué hace |
|---|---|
| `state.py` | `AgentState`: `question`, `incident_query`, `rag_question`, `incident_result`, `context`, `rag_answer`, `answer`, `outcome`. No guarda historial (cada pregunta se responde sola). |
| `planner.py` | Decide las fuentes a partir de la pregunta, sin que el usuario las nombre. Una cláusula que pide datos de tickets (número, «revisa/consulta/lista…», un estado, «cuántos», «hay») va a la tool; el resto, al RAG. «¿Cómo cerramos los tickets de…?» es un procedimiento, no un dato: va al RAG y a la memoria. También marca `is_statement` cuando el mensaje informa en vez de preguntar. Es determinista y queda visible en la traza. |
| `tools/incidents.py` | `McpIncidentsTool`: desde la tarea 23, el agente es un **cliente MCP** del servidor [`mcps/company-tools`](../../mcps/company-tools/README.md) (`langchain-mcp-adapters`, Streamable HTTP en `MCP_SERVER_URL`). Solo usa `get_incident` y `list_incidents`, con contrato tipado y timeout de 6 s (`MCP_TOOL_TIMEOUT_SECONDS`). Si el servidor, Keycloak o la API fallan o no responden, devuelve `unavailable`; si el ticket no existe (`INCIDENT_NOT_FOUND`), `not_found`. No tiene ningún camino HTTP directo al gestor de incidencias. |
| `answers.py` | Redacta en español la respuesta de la tool, sin modelo. Si la tool no pudo confirmar el estado, lo dice: nunca inventa uno. |
| `nodes.py` | Los nodos, cada uno con una responsabilidad, y las condiciones de salida (`after_receive`, `after_retrieve`). |
| `graph.py` | `build_graph()` y `compile_agent_graph()`. Además de las comprobaciones de LangGraph, rechaza nodos inalcanzables y nodos sin camino a `END`. |
| `pipeline.py` | Carga `data/pipelines/rag.py` una sola vez. Es el mismo módulo que usa `POST /knowledge/query`. |
| `tracing.py` | `JsonlTracer`: un evento JSON por línea (`run_started`, `node`, `run_finished`/`run_failed`), consultable por `trace_id`. |
| `runner.py` | `Agent`: compila el grafo una vez, con `MemorySaver`, y expone `run()`, `trace()` y `checkpoints()`. |
| `router.py` | `POST /agent/query` (con `conversation_id` opcional), `GET /agent/traces/{trace_id}`, `GET /agent/memory` y `GET /agent/memory/audit` (estos tres, solo manager/admin). No tiene lógica de negocio. |
| `memory/` | Tarea 24: `policy.py` (qué se puede y qué no se puede recordar, del briefing del Hito 8), `store.py` (SQLite: memorias, propuestas, auditoría *append-only*), `llm.py` (respuesta + `propuesta_memoria` en una llamada; clasificador de la respuesta del usuario), `agent.py` (`AgentMemory`). |

- **Contrato de nodos.** El nodo `retrieve` llama a `retrieve()` y el nodo `generate` llama a
  `generate_answer(question, context)` con el contexto ya recuperado. Ningún nodo llama a `query()`.
- **Una responsabilidad por tool.** `incident_lookup` solo consulta incidencias. El servidor ofrece también `query_inventory`.
  El cliente del agente tiene únicamente `incidents:read`, por lo que esa consulta queda fuera del grafo.
- **Autenticación (tarea 23).** El agente tiene identidad propia en Keycloak: el cliente `nexova-agent` obtiene un
  token por *client credentials* con el scope `incidents:read` (solo lectura: no puede crear ni cambiar tickets, ni
  leer inventario). El secreto se lee del entorno (`AGENT_OAUTH_CLIENT_SECRET` o `KC_AGENT_CLIENT_SECRET`), nunca del
  código. El token se guarda en memoria hasta 30 s antes de caducar.
- **Fuentes en la traza.** Cada evento `node` lleva `source` (`incident_lookup` o `rag`), y `run_finished` incluye
  `sources` con las fuentes usadas, en orden.
- **Checkpoints.** `MemorySaver` guarda un checkpoint por transición; el `thread_id` es el `trace_id`. Se conservan
  las últimas 200 corridas, porque vive en memoria.
- **Trazas.** Se escriben en `AGENT_TRACE_PATH`; por defecto, `services/agent/.traces/agent-traces.jsonl` (ignorado
  por git). Los chunks aparecen como referencias, con su puntuación pero sin su texto. No se usa LangSmith.
- **Memoria (tarea 24).** Con memoria, el grafo añade `resolve_pending` después de `receive_question`,
  `recall_memory` después de `retrieve` y `propose_memory` después de `generate`. Sin memoria
  (`Agent(memory=None)`, o `AGENT_MEMORY=off` en la API), el grafo es exactamente el de la tarea 22. Nada se escribe
  sin una aprobación explícita y clasificada; nunca se escribe en `nexova_knowledge`. El store vive en
  `AGENT_MEMORY_DB` (por defecto `services/agent/.memory/agent-memory.sqlite3`, ignorado por git). El diseño, en
  [`docs/agent/memory-design.md`](../../docs/agent/memory-design.md).
- **Arranque.** La API carga el paquete como `nexova_agent` (`services/api/app/main.py`). Si el grafo tiene un
  error estructural, la API no arranca.

```bash
python -m pytest tests/pipelines/test_agent_graph.py tests/pipelines/test_agent_evals.py   # grafo + evals
python -m pytest tests/pipelines/test_agent_memory.py                                      # memoria (tarea 24)
services/api/.venv/bin/python scripts/record_agent_traces.py   # vuelve a grabar las trazas (Qdrant + LLM en vivo)
```

## Harness y soporte por cuenta (tarea 25)

La API ahora utiliza el dominio de soporte de Roberto Díaz definido en el briefing de harness. `support.py` conserva la recuperación existente y sustituye el prompt comercial solo para `/agent/query`. `harness.py` protege los nodos del mismo grafo, las entradas, los datos externos, las propuestas y las respuestas.

Sin un manifiesto confiable `AGENT_SUPPORT_ACCESS_FILE`, el agente no accede a tickets, documentos ni memoria. Cada cuenta usa memoria y trazas separadas; no se importan notas globales. Los listados globales se rechazan. La traza protegida conserva nodos y eventos de guardrails, sin texto del usuario o del modelo.

[Diseño, permisos y límites](../../docs/agent/harness-design.md) · [Evidencia y reproducción](../../docs/evidence/ai-eng-agent-harness/README.md) · [Guía de aprendizaje](../../docs/aprendizajes/ai-eng-agent-harness.md).

Las descripciones anteriores documentan la evolución de las tareas 21–24. Para la factory HTTP actual prevalecen el aislamiento y las reglas de esta sección. No hay despliegue en producción.
