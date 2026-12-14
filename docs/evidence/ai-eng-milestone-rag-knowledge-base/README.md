# Evidencia — Hito 7: RAG y base de conocimiento

Todo corrió en local:
- Qdrant `qdrant/qdrant:v1.20.3` en el `docker-compose.yml` de desarrollo (127.0.0.1:6333);
- la API nativa (uvicorn) con `services/api/.env`;
- los modelos gratuitos de 4Geeks: embeddings `online/openrouter/perplexity/pplx-embed-v1-0.6b` (1024 dimensiones) y generación `online/openrouter/openai/gpt-6-luna`.

No se tocó el VPS, Supabase ni `docker-compose.prod.yml`. Las claves del LLM no aparecen en ningún archivo.

El diseño está en [`docs/rag/rag-design.md`](../../rag/rag-design.md).

| Archivo | Qué demuestra |
|---|---|
| `setup.txt` | `setup()` ejecutado dos veces: los mismos 14 puntos (4 + 3 + 3 + 4 chunks por documento) y 0 duplicados. Colección `nexova_knowledge`: estado `green`, 1024 dimensiones, coseno, índices de payload. |
| `recall-at-3.txt` | `scripts/evaluate_rag.py`: Recall@3 del 93% (13/14), con y sin `min_score` 0.30 (objetivo: 80%). Puntuación de cada pregunta esperada; las 6 preguntas fuera de dominio puntúan ≤ 0.13 y `retrieve()` no devuelve nada. Detalle en `data/eval/rag/recall_at_3.json`. |
| `answers.txt` | `query()` de extremo a extremo, con el log del servidor (`kept=n/5` por el umbral). Precios exactos, «22% → 15%» remitido a Marcos Ibáñez, plazos como promedios, transparencia sobre la competencia, «no consta» para las oficinas y `NO_CONTEXT_ANSWER` fuera de dominio. |
| `endpoint.txt` | `POST /knowledge/query` real: 200 con solo `{"answer"}` en unos 2 s; 401 sin token. |
| `ui-live.txt`, `ui-empty.png`, `ui-answer.png`, `ui-out-of-domain.png` | La vista «Base de conocimiento» del backoffice en Chrome headless (CDP), vía el proxy de `serve.cjs` contra la API real: estado vacío, respuesta con su fuente (1,4 s), pregunta fuera de dominio y el enlace de navegación activo. |

## Pruebas automáticas

- `tests/pipelines/test_rag.py`: 14 pruebas, con Qdrant en memoria y el LLM simulado.
- `services/api/tests/test_knowledge_api.py`: 6 pruebas del endpoint.
- `uis/backoffice/inventory/tests/knowledge.test.ts`: 6 pruebas de la UI (carga, error 503 distinto de una respuesta, validación, 401 y ejemplos), más la protección de la ruta en `routes.test.ts`.
