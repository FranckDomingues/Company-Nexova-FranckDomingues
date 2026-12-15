# Evidencia — Agente LangGraph, Parte 1 (tarea 21)

Todo corrió en local:
- API nativa (uvicorn :8010) con un almacén de usuarios temporal, sin Supabase;
- Qdrant del `docker-compose.yml` de desarrollo (colección `nexova_knowledge`, 14 puntos);
- los modelos de 4Geeks de la tarea 20.

LangGraph 1.3.3 con `MemorySaver`. El tracing es un JSONL propio, sin LangSmith. No se tocó el VPS ni producción.

| Archivo | Qué demuestra |
|---|---|
| `graph-and-compile.txt` | El grafo compilado (Mermaid), con aristas condicionales `valid`/`rejected` y `has_context`/`no_context`. Errores estructurales detectados al compilar: arista a un nodo inexistente y nodo huérfano, cada uno con un `AgentGraphError` claro. |
| `endpoint.txt` | `POST /agent/query` en vivo: precio (200, unos 2,4 s), descuento del 22% al 15% remitido a Marcos Ibáñez (200), fuera de dominio con respuesta honesta (200, 0,24 s, sin LLM), pregunta vacía (422 con mensaje claro), y 401 sin token. Cada respuesta lleva su `trace_id`. |
| `trace-export.json` | Export de `GET /agent/traces/{id}` de una corrida completa: `run_started` → `receive_question` → `retrieve` (5 chunks con su puntuación) → `generate` → `run_finished`, más los checkpoints de cada transición. |
| `node-failure.txt` | Qdrant parado: falla el nodo `retrieve` y el cliente recibe un 503 genérico con `trace_id`, sin stack trace. La traza registra el nodo, el error y los checkpoints hasta `retrieve`. |
| `evals.txt` | 22 evals sobre las trazas grabadas (`data/eval/agent/traces.jsonl`), incluido el anclaje en el BRIEFING. También documenta el primer fallo y por qué se corrigió la expectativa (sin volver a grabar). |
| `tests-pipelines.txt` | `tests/pipelines`: 87 passed + 1 skipped. Incluye los tests RAG de la tarea 20, que siguen en verde. |
| `mutation.txt` | 4 de 4 mutaciones del grafo detectadas por `test_agent_graph.py`. |

**Comando único de los evals:**

```bash
python -m pytest tests/pipelines/test_agent_evals.py
```

**Para volver a grabar las trazas** (necesita Qdrant y el LLM en vivo):

```bash
services/api/.venv/bin/python scripts/record_agent_traces.py
```
