# Evidencia — Hito 8, parte 1: memoria y auto-mejora del agente (tarea 24)

Diseño: [`docs/agent/memory-design.md`](../../agent/memory-design.md).

**Cómo se grabó la ejecución en vivo.** Una API local en `:8010`, con:
- un store de usuarios de prueba y el gestor de incidencias en SQLite con 6 incidencias de demostración;
- Qdrant local con `nexova_knowledge` y el LLM de 4Geeks (`GENERATION_MODEL`, embeddings pplx-embed);
- la memoria en un SQLite temporal.

No se tocó Supabase ni el VPS. El token JWT se firmó con un secreto local de prueba y no aparece en estos archivos.
El `approved_by` es el `user_uuid` del usuario de prueba, nunca su email.

| Archivo | Qué muestra |
|---|---|
| [`live-cycles.txt`](live-cycles.txt), [`live-cycles.json`](live-cycles.json) | 20 turnos en vivo: los 3 + 3 ejemplos del briefing; ciclo aprobado → usado en otra conversación; corrección propuesta como sustitución → aprobada → `superseded`; ciclo rechazado → memoria sin cambios; respuesta ambigua → descartada; edición + pregunta nueva en el mismo mensaje; 3 intentos de guardar lo prohibido. El JSON incluye, al final, `GET /agent/memory` y `GET /agent/memory/audit`. |
| [`trace-proposal.json`](trace-proposal.json), [`trace-approval.json`](trace-approval.json), [`trace-recall.json`](trace-recall.json) | `GET /agent/traces/{id}` del ciclo 1: el turno que propone, el que aprueba (`receive_question → resolve_pending → respond`) y el de otra conversación que recupera la nota (`sources: ["rag", "memory"]`). |
| [`live-poisoning.txt`](live-poisoning.txt) | Envenenamiento: (1) el modelo se niega a proponer «el outsourcing ya no tiene tamaño mínimo»; (2) con esa nota escrita directamente en el store, el agente la recupera pero responde con los 5 agentes documentados; (3) tras ampliar `commercial_terms`, el store la bloquea. |
| [`similarity-calibration.txt`](similarity-calibration.txt) | Similitud coseno real: relacionadas 0,51–0,87 frente a no relacionadas ≤ 0,27 (umbral de recuerdo 0,45). Reformulación, corrección y alcance más estrecho se solapan (0,80–0,92), y por eso la sustitución la decide el usuario. |
| [`tests-memory.txt`](tests-memory.txt) | Las 48 pruebas de `tests/pipelines/test_agent_memory.py`, una por línea. |
| [`tests-pipelines.txt`](tests-pipelines.txt), [`tests-api.txt`](tests-api.txt) | Suites completas. En la API se excluyen siempre los tests en vivo (`test_inventory_postgres.py`, `test_resend_live.py`). |
| [`mutation.txt`](mutation.txt) | 8 de 8 mutantes detectados: cada uno rompe una garantía (umbral de confianza, actor, política al proponer y al editar, caducidad, cambio de tema, pregunta visible, sustitución). Más una sonda de import de Qdrant. |

## Criterio → evidencia

| Criterio oficial | Evidencia |
|---|---|
| Arquitectura justificada | `memory-design.md` §2.1 (semántica con embeddings en SQLite; episódica, knowledge graph y fine-tuning descartados; unificada con etiqueta de línea de negocio) |
| Nunca escribe en `*_knowledge` | store SQLite aparte; `test_memory_never_touches_the_rag_collection` (por AST) más la sonda de `mutation.txt` |
| Interfaz explícita de lectura/escritura | `MemoryStore.recall / propose / resolve / consolidate`; el prompt solo recibe las ≤ 3 notas relevantes |
| Distingue memorable de no memorable (3 + 3) | `live-cycles.txt` (memorable-1..3: `pending`; no-memorable-1..3: sin propuesta); pruebas parametrizadas |
| Propuesta en la misma conversación | la pregunta «¿Quieres que recuerde esto…?» al final de la misma respuesta (`live-cycles.txt`) |
| Ninguna escritura sin decisión explícita, bien clasificada | clasificador con salida estructurada y confianza ≥ 0,8; `test_doubt_is_never_an_approval`; mutantes 1 y 6 |
| Una sola pendiente; silencio o ambigüedad = no | índice único parcial en SQLite; `test_one_pending_proposal_per_conversation`; caducidad a los 30 min; «Mmm, no sé…» → `discarded_ambiguous` en vivo |
| Auditoría de cada propuesta y resultado | tabla `audit` *append-only* (triggers); `GET /agent/memory/audit` en `live-cycles.json`; `test_audit_log_is_append_only` |
| Consolidación y limpieza documentadas y funcionando | `memory-design.md` §2.3; sustitución aprobada en vivo (`memory_superseded`); pruebas de archivo a los 180 días y de tope de 50 por línea |
| Dos ciclos completos (aprobado y rechazado) | `live-cycles.txt`: ciclo-1 (aprobar → recuperada en una conversación nueva) y ciclo-2 (rechazar → la conversación nueva no tiene la nota) |
| Decisiones según el BRIEFING, sobre todo lo que nunca se recuerda | `policy.py` y `memory-design.md` §2.2; intentos prohibidos en vivo y `test_forbidden_content_is_blocked_even_if_the_model_proposes_it` |
