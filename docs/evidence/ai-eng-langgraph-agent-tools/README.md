# Evidencia — Agente LangGraph, Parte 2: herramientas fuera del RAG (tarea 22)

Todo corrió en local:
- la API nativa (uvicorn :8010) con su gestor de incidencias sobre un SQLite nuevo en el scratchpad de la sesión, sin
  Supabase ni la base del repo;
- Qdrant de desarrollo y los modelos de 4Geeks.

El agente, dentro de la API, consulta el gestor de incidencias por HTTP (`INCIDENTS_API_URL=http://127.0.0.1:8010`).

| Archivo | Qué demuestra |
|---|---|
| `incident-manager-seed.txt` | Las 6 incidencias de prueba se crearon con la propia API (`POST` y `PATCH /status`); la tool lee esos datos reales, sin datos simulados. |
| `endpoint.txt` | `POST /agent/query` en vivo: estado del ticket #2 (tool), incidencias abiertas en Miami (tool con filtros), precio de la formación (RAG), ticket #1 + plazo medio (tool y después RAG), y ticket 482 inexistente («No encuentro…»). |
| `trace-tool-run.json` | Traza de una corrida que usó la tool de tickets: `incident_lookup` con `source=incident_lookup` y `sources: ["incident_lookup"]`. |
| `trace-rag-run.json` | Traza de una corrida que usó el RAG: `retrieve` con `source=rag` y `sources: ["rag"]`. |
| `trace-tool-and-rag-run.json` | Pregunta mixta: primero la tool y después el RAG, solo sobre su propia parte. |
| `evals.txt` | 49 evals sobre las 13 trazas grabadas (`data/eval/agent/`), incluidos los nuevos de enrutamiento y fallback. Caídas probadas: gestor caído (conexión rechazada) y gestor lento (responde a los 10 s; la tool corta a los 4 s). |
| `tests-pipelines.txt` | `tests/pipelines`: 141 passed + 1 skipped. Los tests RAG de la tarea 20 y los del grafo de la 21 siguen en verde. |
| `mutation.txt` | 5 de 5 mutaciones detectadas: enrutado, pregunta mixta, timeout, fallback y planner. |

**Comando de los evals:**

```bash
python -m pytest tests/pipelines/test_agent_evals.py
```
