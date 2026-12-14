# Diseño RAG — Base de conocimiento comercial de Nexova

Este documento explica cómo funciona el RAG de Nexova (Hito 7) sin necesidad de leer el código. La referencia de
negocio es el briefing del hito (`nexova-briefings/07-trainning-rag__nexova-BRIEFING.es.md` en el repo de notas,
copiado del syllabus de 4Geeks). Las secciones citadas como §N son de ese briefing.

**Para quién es.** Lo consultan los 18 account managers y SDRs del equipo de Marcos Ibáñez (Director de Ventas),
antes o durante una llamada con un prospecto. Preguntan por precios, plazos, garantías y cómo responder
objeciones, y necesitan respuestas exactas con su fuente.

| Pieza | Dónde |
|---|---|
| Corpus (4 documentos, copiados literalmente del syllabus) | [`docs/company-knowledge-base/`](../company-knowledge-base/) |
| Chunking, `embed()`, `setup()` | [`data/process/rag.py`](../../data/process/rag.py) |
| `retrieve()`, `generate_answer()`, `query()` | [`data/pipelines/rag.py`](../../data/pipelines/rag.py) |
| `POST /knowledge/query` | [`services/api/app/routes/knowledge.py`](../../services/api/app/routes/knowledge.py) |
| Vista del backoffice `/backoffice/inventory/knowledge` | [`uis/backoffice/inventory/src/views/knowledge.ts`](../../uis/backoffice/inventory/src/views/knowledge.ts) |
| Preguntas de prueba y Recall@3 | [`data/eval/test-queries.json`](../../data/eval/test-queries.json), [`scripts/evaluate_rag.py`](../../scripts/evaluate_rag.py) |
| Pruebas unitarias | [`tests/pipelines/test_rag.py`](../../tests/pipelines/test_rag.py), [`services/api/tests/test_knowledge_api.py`](../../services/api/tests/test_knowledge_api.py) |
| Evidencia | [`docs/evidence/ai-eng-milestone-rag-knowledge-base/`](../evidence/ai-eng-milestone-rag-knowledge-base/) |

## 1. Proceso RAG de extremo a extremo

```
docs/company-knowledge-base/*.es.md
        │  setup()  (python data/process/rag.py)
        ▼
 chunk_document() ── 14 chunks ──► embed("título — sección\ncuerpo") ──► Qdrant: nexova_knowledge
                                                                       (upsert con ID uuid5, borra obsoletos)
────────────────────────────────────── al consultar ──────────────────────────────────────
 Backoffice ─► POST /knowledge/query {question} ─► query(question)
                                                    │
                                 retrieve(question) │ embed(question) → top-5 coseno → descarta < min_score
                                                    ▼
                              generate_answer(question, chunks)
                                 ├─ sin chunks → respuesta fija "no tengo información suficiente" (sin LLM)
                                 └─ prompt (voz + 6 reglas + CONTEXTO numerado) → modelo de generación
                                                    ▼
                                          {"answer": "… Fuente: <documento> · <sección>"}
```

1. **Indexación (`setup()`, `data/process/rag.py`).** Lee los cuatro documentos de §2 desde
   `docs/company-knowledge-base/` y los divide en chunks (sección 2 de este documento). Crea la colección
   `nexova_knowledge` si no existe, o la recrea si cambió la dimensión o la métrica. Después embebe cada chunk y
   hace upsert.
   - **Payload de cada punto (§3):** `company`, `source_document`, `section`, `language`, `chunk_index`, y `text`
     con el cuerpo que va al prompt.
   - **Índices de payload:** `company`, `source_document` y `language`, todos keyword, para que el agente de la
     tarea 21 pueda filtrar.
2. **Recuperación (`retrieve()`, `data/pipelines/rag.py`).** Embebe la pregunta con la misma `embed()` y pide a
   Qdrant los `k=5` vecinos más cercanos. Descarta los que quedan por debajo de `min_score` (0.30) y devuelve los
   payloads supervivientes con su `score`, de mejor a peor. Puede devolver menos de 5 resultados, o ninguno. Los
   puntos de Qdrant y las puntuaciones solo se registran en el log del servidor.
3. **Generación (`generate_answer()`).** Si no hay contexto, devuelve `NO_CONTEXT_ANSWER` sin llamar al LLM: no
   hay nada sobre lo que generar y así no puede inventar. Si hay contexto, arma los mensajes así:
   - el **system prompt** con la voz y las reglas de §4/§6;
   - un mensaje de usuario con el **CONTEXTO**: cada chunk numerado con su `source_document` y su `section`;
   - después, la **PREGUNTA**.

   Llama al modelo de generación con temperatura 0.1.
4. **`query(question)`** es literalmente `generate_answer(question, retrieve(question))`, y es la única función
   que llaman los consumidores externos. El agente LangGraph (tarea 21) podrá llamar a `retrieve()` y a
   `generate_answer()` como pasos separados.
5. **Endpoint.** `POST /knowledge/query` exige un usuario autenticado y valida la pregunta: de 3 a 1000
   caracteres, recortada y sin campos extra. Después carga `query` desde `data/pipelines/rag.py` y devuelve solo
   `{"answer": "..."}`.
   - El router no tiene lógica propia de recuperación ni de generación.
   - Cualquier fallo (Qdrant caído, LLM sin red) se devuelve como un 503 genérico. El detalle queda en el log, así
     que el cliente nunca recibe chunks ni puntuaciones.
6. **Interfaz.** La vista «Base de conocimiento» del backoffice tiene:
   - un formulario con preguntas de ejemplo;
   - un estado «Buscando…» con el botón desactivado;
   - la respuesta con su pregunta;
   - errores distintos de una respuesta: 503 («no disponible»), validación, o 401 (que vuelve al login).

   El backoffice no tiene modo oscuro en su design system: hay 0 clases `dark:` y un CSS de Tailwind precompilado.
   Por eso la vista usa solo las clases existentes (`UI.card`, `UI.input`, `UI.primary`, `UI.error`) y no añade
   un modo oscuro que el resto de páginas no tiene.

## 2. Estrategia de chunking

**Estrategia: por párrafo semántico, con dos reglas de unión para no separar nunca una regla de su condición.**

Los cuatro documentos son cortos (de 2 a 3 KB), no tienen subtítulos y cada párrafo ya es una unidad de sentido.
Por eso no sirven ni el corte por encabezados ni el de tamaño fijo con solapamiento:
- el corte por encabezados daría un chunk por documento, demasiado grande para que el top-3 sea preciso;
- el tamaño fijo cortaría listas de precios y respuestas a objeciones por la mitad.

Las unidades de cada documento son:

| Documento (`source_document`) | Unidad semántica | Chunks |
|---|---|---|
| `service-lines` | una línea de servicio numerada (qué incluye, para quién), más la regla «se contratan de forma independiente» | 4 |
| `pricing-model` | la lista de precios de una línea de servicio, con su etiqueta («Headhunting ejecutivo:» + sus viñetas) | 3 |
| `hiring-process-sla` | la tabla de plazos medios con su advertencia, la regla de escalado de 4 semanas, y la excepción de ubicación | 3 |
| `objection-handling` | una objeción entre comillas con su respuesta completa | 4 |

**Total: 14 chunks**, de 106 a 454 caracteres (unos 300 de media). §5 pide al menos 3 por documento y se
cumple.

**Reglas de unión.** Las implementa `chunk_document()`:
1. **Lead-in + bloque.** Un párrafo de una sola línea que termina en «:» se une al párrafo que introduce. Por
   ejemplo, «Tiempos de entrega comprometidos por tipo de búsqueda:» se une a su lista de plazos. Así la lista
   nunca queda sin su título.
2. **Referencia hacia atrás.** Un párrafo que empieza por *Estos/Estas/Este/Esta/Esto* se une al anterior. Por
   ejemplo, «Estos tiempos son promedios… no son garantías contractuales» viaja siempre con las cifras que
   matiza. Así cumplimos §6: los plazos se presentan como promedios.

Las frases nunca se cortan y las líneas partidas se vuelven a unir. Las viñetas (`-`) y los ítems numerados se
conservan en su propia línea.

**`section`.** Para que la fuente que cita la respuesta tenga sentido, `section` es:
- la etiqueta del bloque («Outsourcing de soporte al cliente»);
- el nombre de la línea de servicio numerada;
- la objeción entre comillas («¿Puedo pagar todo al final…?»);
- o, si no hay ninguna de las anteriores, la primera frase, recortada a 90 caracteres.

**Texto embebido.** El texto que se embebe no es solo el cuerpo: es `"<título del documento> — <section>\n<cuerpo>"`.
Esa cabecera permite que un chunk corto como «Cada línea de servicio se contrata de forma independiente» encaje con
preguntas sobre su tema. El payload `text` guarda solo el cuerpo, que es lo que entra al prompt.

**Idempotencia.** Usamos IDs deterministas en vez de limpiar y recargar:
- el ID de cada punto es `uuid5("nexova:<source_document>:<chunk_index>")`, y `setup()` hace upsert;
- después borra los puntos de la colección que el corpus ya no produce (por ejemplo, si un documento pasa de 4 a
  3 chunks).

Ejecutar `setup()` dos veces deja los mismos 14 puntos: `setup.txt` lo muestra con dos ejecuciones reales, y hay
una prueba con Qdrant en memoria. Usar IDs deterministas evita también la ventana en la que la colección estaría
vacía con limpiar-y-recargar.

## 3. Prácticas de embeddings

| | Valor |
|---|---|
| Modelo de embeddings (`EMBEDDING_MODEL`) | `online/openrouter/perplexity/pplx-embed-v1-0.6b`, del acceso gratuito de 4Geeks para estudiantes de AI Engineering |
| Modelo de generación (`GENERATION_MODEL`) | `online/openrouter/openai/gpt-6-luna`, del mismo acceso de 4Geeks |
| Cliente | SDK `openai` contra el endpoint compatible de 4Geeks (`LLM_BASE_URL` y `LLM_API_KEY` en `services/api/.env`, nunca en el repo) |
| Dimensión del vector | 1024 (la colección se crea con la dimensión del primer embedding y se recrea si no coincide) |
| Métrica en Qdrant | Coseno |
| `min_score` | 0.30 (configurable con `RAG_MIN_SCORE`) |
| Qdrant | `qdrant/qdrant:v1.20.3` en el `docker-compose.yml` de desarrollo (127.0.0.1:6333, volumen `qdrant-data`). No se despliega en el VPS. |

- **Modelos distintos.** `embedding_model()` lanza un error si `EMBEDDING_MODEL` es igual a `GENERATION_MODEL`, y
  `generate_answer()` solo usa `GENERATION_MODEL`. Una prueba lo comprueba.
- **Una sola `embed()`.** `setup()` la usa para cada chunk y `retrieve()` para la pregunta. Siempre aplica el mismo
  preprocesado (`normalize()`): Unicode NFC y espacios colapsados, sin pasar a minúsculas ni quitar tildes, porque
  el modelo es multilingüe y los acentos del español son significativos.
- **Cómo se afinó `min_score`.** Medimos con `scripts/evaluate_rag.py` sobre 14 preguntas de negocio y 6 fuera de
  dominio (`data/eval/rag/recall_at_3.json`):
  - El chunk esperado de las 14 preguntas puntúa entre 0.34 y 0.74; 13 de ellas puntúan 0.52 o más.
  - Las 6 preguntas fuera de dominio (capital de Francia, receta de paella…) tienen como mejor chunk una
    puntuación de 0.13 como máximo.
  - «¿Podemos ofrecer un 15% en vez del 22%?» necesita su chunk de objeción, que puntúa 0.41, para remitir el
    descuento a Marcos Ibáñez (§4).
  - Un primer valor de 0.42 dejaba fuera ese chunk. Con 0.30 se conservan todos los chunks útiles y se descartan
    todas las preguntas ajenas, con margen.
  - Las preguntas que mencionan a Nexova pero que los documentos no cubren (oficinas, vacaciones) puntúan entre
    0.43 y 0.50. Ningún umbral las separa. Las resuelve la regla 1 del prompt: el modelo dice que el contexto no
    lo indica. Esto está verificado en `answers.txt`.

## 4. Prompt: voz, audiencia y reglas de negocio

El system prompt (`SYSTEM_PROMPT`) habla como un vendedor de Nexova: en español, con seguridad y orientado a
cerrar, con frases que el SDR pueda repetir al prospecto. Tiene seis reglas obligatorias:
1. solo el CONTEXTO;
2. porcentajes, importes y plazos copiados exactamente (faithfulness, §4);
3. ningún descuento sobre el 22%; cualquier condición no documentada requiere la aprobación de Marcos Ibáñez (§6);
4. los plazos como promedios, con la garantía de reemplazo de 6 meses como única garantía contractual (§6);
5. transparencia sobre clientes de la competencia (§6);
6. respuestas breves que terminan con «Fuente: <source_document> · <section>» por cada chunk usado, para que
   sean trazables (§7).

## 5. Resultados

- **Recall@3 = 93% (13/14)**, tanto sin umbral como con `min_score` 0.30. El objetivo de §4 es el 80%.
  - El único fallo es «¿Puede un cliente contratar solo la formación?», cuyo chunk `service-lines#3` queda 5.º con
    0.34. Aun así se recupera, entra en el contexto y la respuesta es correcta.
  - Ejecución: `services/api/.venv/bin/python scripts/evaluate_rag.py` (Qdrant local levantado).
- **Respuestas de extremo a extremo** (`answers.txt`):
  - los precios y plazos coinciden con los documentos;
  - «bajar del 22% al 15%» se remite a Marcos Ibáñez;
  - las preguntas fuera de dominio reciben `NO_CONTEXT_ANSWER`.
- **Pruebas:**
  - `python -m pytest tests/pipelines/test_rag.py`: 14 pruebas, con Qdrant en memoria y un LLM simulado, sin red;
  - `services/api/tests/test_knowledge_api.py`: 6 pruebas;
  - `uis/backoffice/inventory/tests/knowledge.test.ts`: 6 pruebas.

## 6. Cómo ejecutarlo en local

```bash
docker compose up -d qdrant                                   # Qdrant de desarrollo (127.0.0.1:6333)
services/api/.venv/bin/python data/process/rag.py             # setup(): indexa los 4 documentos (idempotente)
services/api/.venv/bin/python scripts/evaluate_rag.py         # Recall@3 → data/eval/rag/recall_at_3.json
cd services/api && env -u VIRTUAL_ENV uv run uvicorn app.main:app --port 8000   # POST /knowledge/query
```

Las variables `LLM_BASE_URL`, `LLM_API_KEY`, `EMBEDDING_MODEL` y `GENERATION_MODEL` se leen de
`services/api/.env`. `QDRANT_URL` vale por defecto `http://localhost:6333`; dentro de docker compose es
`http://qdrant:6333`.
