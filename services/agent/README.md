# services/agent — Agente de soporte comercial con LangGraph (tareas 21–22)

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
| `planner.py` | Decide las fuentes a partir de la pregunta, sin que el usuario las nombre. Una cláusula sobre un ticket/incidencia (o «caso/#» con número) va a la tool; el resto, al RAG. Es determinista y queda visible en la traza. |
| `tools/incidents.py` | Tool de solo lectura sobre el gestor de incidencias (`GET /api/incidents[/{id}]`, en `INCIDENTS_API_URL`), con contrato tipado y timeout de 4 s. Si falla o no responde, devuelve `unavailable`; si el ticket no existe, `not_found`. |
| `answers.py` | Redacta en español la respuesta de la tool, sin modelo. Si la tool no pudo confirmar el estado, lo dice: nunca inventa uno. |
| `nodes.py` | Los nodos, cada uno con una responsabilidad, y las condiciones de salida (`after_receive`, `after_retrieve`). |
| `graph.py` | `build_graph()` y `compile_agent_graph()`. Además de las comprobaciones de LangGraph, rechaza nodos inalcanzables y nodos sin camino a `END`. |
| `pipeline.py` | Carga `data/pipelines/rag.py` una sola vez. Es el mismo módulo que usa `POST /knowledge/query`. |
| `tracing.py` | `JsonlTracer`: un evento JSON por línea (`run_started`, `node`, `run_finished`/`run_failed`), consultable por `trace_id`. |
| `runner.py` | `Agent`: compila el grafo una vez, con `MemorySaver`, y expone `run()`, `trace()` y `checkpoints()`. |
| `router.py` | `POST /agent/query` y `GET /agent/traces/{trace_id}` (solo manager/admin). No tiene lógica de negocio. |

- **Contrato de nodos.** El nodo `retrieve` llama a `retrieve()` y el nodo `generate` llama a
  `generate_answer(question, context)` con el contexto ya recuperado. Ningún nodo llama a `query()`.
- **Una responsabilidad por tool.** `incident_lookup` solo consulta incidencias. No hay tool de inventario (el
  extra opcional): su endpoint exige el JWT del usuario, y pasarlo por el grafo lo dejaría en estado y traza.
- **Autenticación.** El gestor de incidencias no tiene autenticación hoy. Si se define `INCIDENTS_API_TOKEN`, la tool
  lo envía como bearer; el valor se lee del entorno, nunca del código.
- **Fuentes en la traza.** Cada evento `node` lleva `source` (`incident_lookup` o `rag`), y `run_finished` incluye
  `sources` con las fuentes usadas, en orden.
- **Checkpoints.** `MemorySaver` guarda un checkpoint por transición; el `thread_id` es el `trace_id`. Se conservan
  las últimas 200 corridas, porque vive en memoria.
- **Trazas.** Se escriben en `AGENT_TRACE_PATH`; por defecto, `services/agent/.traces/agent-traces.jsonl` (ignorado
  por git). Los chunks aparecen como referencias, con su puntuación pero sin su texto. No se usa LangSmith.
- **Arranque.** La API carga el paquete como `nexova_agent` (`services/api/app/main.py`). Si el grafo tiene un
  error estructural, la API no arranca.

```bash
python -m pytest tests/pipelines/test_agent_graph.py tests/pipelines/test_agent_evals.py   # grafo + evals
services/api/.venv/bin/python scripts/record_agent_traces.py   # vuelve a grabar las trazas (Qdrant + LLM en vivo)
```
