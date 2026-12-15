# services/agent — Agente de soporte comercial con LangGraph (tarea 21)

El RAG de la tarea 20 (`data/pipelines/rag.py`) convertido en un grafo explícito y trazable. **Solo en local**: la
imagen de producción no copia `services/agent/` y el VPS no lo ejecuta.

```
START → receive_question ─(rejected)────────────────────────────► END
                │ (valid)
                ▼
            retrieve ─(no_context)──► no_context ────────────────► END
                │ (has_context)
                ▼
            generate ────────────────────────────────────────────► END
```

| Archivo | Qué hace |
|---|---|
| `state.py` | `AgentState`: `question`, `context`, `answer`, `outcome`. No guarda historial (cada pregunta se responde sola). |
| `nodes.py` | Los nodos, cada uno con una responsabilidad, y las condiciones de salida (`after_receive`, `after_retrieve`). |
| `graph.py` | `build_graph()` y `compile_agent_graph()`. Además de las comprobaciones de LangGraph, rechaza nodos inalcanzables y nodos sin camino a `END`. |
| `pipeline.py` | Carga `data/pipelines/rag.py` una sola vez. Es el mismo módulo que usa `POST /knowledge/query`. |
| `tracing.py` | `JsonlTracer`: un evento JSON por línea (`run_started`, `node`, `run_finished`/`run_failed`), consultable por `trace_id`. |
| `runner.py` | `Agent`: compila el grafo una vez, con `MemorySaver`, y expone `run()`, `trace()` y `checkpoints()`. |
| `router.py` | `POST /agent/query` y `GET /agent/traces/{trace_id}` (solo manager/admin). No tiene lógica de negocio. |

- **Contrato de nodos.** El nodo `retrieve` llama a `retrieve()` y el nodo `generate` llama a
  `generate_answer(question, context)` con el contexto ya recuperado. Ningún nodo llama a `query()`.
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
