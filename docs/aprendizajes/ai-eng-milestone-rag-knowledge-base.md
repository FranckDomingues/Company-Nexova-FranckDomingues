# Hito 7 — RAG y base de conocimiento (Nexova)

- **Qué pedía el reto:** convertir los 4 documentos comerciales de Nexova en una base de conocimiento en Qdrant
  que el equipo de ventas pueda consultar. Hacía falta:
  - un pipeline separado en `setup`, `embed`, `retrieve` y `query` (con la generación en su propia función);
  - un endpoint `POST /knowledge/query` y una UI mínima;
  - pruebas con mocks, Recall@3 ≥ 80% sobre preguntas propias, y un documento de diseño.

- **Qué se hizo y decisiones clave:**
  - `docs/company-knowledge-base/`: los 4 `.es.md` copiados literalmente del syllabus con `gh api`, sin
    reescribirlos.
  - `data/process/rag.py`:
    - chunking por párrafo, con dos reglas de unión (lead-in «…:» + bloque; «Estos/Esto…» + el párrafo
      anterior) → 14 chunks;
    - `embed()` con el modelo de embeddings de 4Geeks; se niega a usar el de generación;
    - `setup()` idempotente con IDs `uuid5` y borrado de puntos obsoletos.
  - `data/pipelines/rag.py`:
    - `retrieve()` con `min_score` 0.30, afinado con datos reales;
    - `generate_answer()` con la voz de vendedor de Nexova y 6 reglas de negocio del BRIEFING;
    - `query()` = `generate_answer(q, retrieve(q))`;
    - sin contexto, respuesta fija sin llamar al LLM.
  - `services/api/app/routes/knowledge.py`:
    - el router solo valida y llama a `query()`, cargado por ruta;
    - cualquier fallo se devuelve como un 503 genérico, nunca con chunks ni puntuaciones.
  - `uis/backoffice/inventory/src/views/knowledge.ts`:
    - una vista con estados de carga, error y validación;
    - usa solo las clases del CSS de Tailwind precompilado, porque el CSS está purgado: una clase nueva no
      existiría.
  - Qdrant solo en el `docker-compose.yml` de desarrollo (decisión de Francisco); nada en el VPS.

- **Conceptos clave:**
  - **Embeddings ≠ generación:** son dos modelos distintos (`pplx-embed-v1-0.6b` y `gpt-6-luna`), y el mismo
    `embed()` sirve al indexar y al consultar. Si los vectores salen de modelos distintos, el coseno no
    significa nada.
  - **El umbral se mide, no se adivina:** 0.42 parecía razonable, pero dejaba fuera el chunk de «22% → 15%»
    (0.41). Con los datos, los chunks esperados van de 0.34 a 0.74 y las preguntas fuera de dominio llegan como
    mucho a 0.13, así que 0.30 deja margen.
  - **Lo que un umbral no puede filtrar:** «¿dónde están las oficinas?» puntúa 0.43–0.50 porque habla de Nexova.
    Lo resuelve el prompt (regla 1: «si el contexto no lo cubre, dilo»), no la búsqueda.
  - **Texto embebido ≠ texto del prompt:** se embebe `título — sección\ncuerpo` para que los chunks cortos
    encuentren su tema, pero al prompt solo va el cuerpo.
  - **Idempotencia por IDs deterministas:** volver a ejecutar es un upsert de los mismos IDs; no hace falta
    vaciar la colección.

- **Comandos que conviene recordar:**
  ```bash
  docker compose up -d qdrant
  services/api/.venv/bin/python data/process/rag.py          # setup()
  services/api/.venv/bin/python scripts/evaluate_rag.py      # Recall@3
  python -m pytest tests/pipelines/test_rag.py
  cd services/api && env -u VIRTUAL_ENV uv run pytest tests/test_knowledge_api.py
  cd uis/backoffice/inventory && npx jest tests/knowledge.test.ts
  ```

- **Errores que aparecieron y cómo se resolvieron:**
  - La `section` de un chunk salía de una viñeta (`hiring-process-sla#0`). Se resolvió con la regla `labelled`:
    la sección es la etiqueta del bloque solo si el bloque es un ítem numerado o su primera línea termina en «:».
  - `min_score` 0.42 era demasiado estricto (ver arriba). Se bajó a 0.30.
  - Registrar un usuario de prueba con `full_name` daba 422, porque el esquema prohíbe campos extra. Se registró
    solo con email y contraseña.

- **Dónde aplicarlo en el futuro:**
  - La tarea 21 (agente LangGraph) llama a `retrieve()` y a `generate_answer()` como nodos separados.
  - Cualquier corpus corto sin encabezados puede usar el chunking por párrafo con reglas de unión.
  - Cualquier umbral de similitud se afina con preguntas fuera de dominio y casos límite.

- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| `setup`, `embed`, `retrieve` y `query` separados, cada uno con una responsabilidad | `data/process/rag.py`, `data/pipelines/rag.py`; `test_query_is_retrieve_then_generate_answer` |
| La generación está en `generate_answer()` y `query()` = `retrieve` + `generate_answer` | ídem |
| Los documentos están en `docs/company-knowledge-base/` y son lo que se indexa | `load_chunks()`; `setup.txt` |
| El chunking respeta las unidades semánticas | `test_conditions_stay_with_the_rule_they_qualify`; `rag-design.md` §2 |
| Metadatos `source_document` y `section` en cada punto | `test_payload_follows_the_briefing_structure…`; `setup.txt` |
| Modelo de embeddings distinto del de generación | `test_embed_refuses_the_generation_model`; `answers.txt` (cabecera) |
| Umbral mínimo; no fuerza k resultados | `test_retrieve_drops_chunks_below_min_score…`; log `kept=n/5` en `answers.txt` |
| La respuesta es generada, no texto crudo de Qdrant | `test_query_returns_the_generation_model_output…`; `test_never_returns_chunks_or_scores` |
| El endpoint reutiliza `data/pipelines/` | `test_router_has_no_retrieval_or_generation_logic`; `endpoint.txt` |
| La UI hace la consulta y muestra la respuesta | `knowledge.test.ts`; `ui-answer.png` |
| Pruebas con mocks para `retrieve` y `query`, en verde | 14 en `test_rag.py`; 48 + 1 omitida en `tests/pipelines` |
| Voz y audiencia del BRIEFING; solo contexto | `test_the_prompt_carries_the_briefing_voice…`; `answers.txt` |
| Sin contexto → «no hay información suficiente» | `test_without_context…`; `ui-out-of-domain.png` |
| `test-queries.json` con ≥ 8 preguntas que cubren los 4 documentos | 14 + 6 fuera de dominio; `data/eval/test-queries.json` |
| Recall@3 ≥ 80% | 93%; `recall-at-3.txt` |
| Los valores coinciden con el BRIEFING | `nexova_knowledge`, campos de §3, 22%, 6 meses, Marcos Ibáñez |
| `rag-design.md` explica el proceso, el chunking y los embeddings | `docs/rag/rag-design.md` |
