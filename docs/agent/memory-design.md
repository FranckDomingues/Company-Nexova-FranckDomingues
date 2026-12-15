# Diseño de la memoria del agente — Hito 8, parte 1

Este documento explica la memoria del agente de soporte de Nexova sin necesidad de leer el código. Hay dos
referencias de negocio. La primera es el briefing del hito
(`nexova-briefings/08-agent-engineering__memory__nexova-BRIEFING.es.md` en el repo de notas, copiado del syllabus de
4Geeks). La segunda es el enunciado `ai-eng-milestone-agentic-engineering`.

**El problema.** Roberto Díaz (Customer Support Lead) cuenta que sus 30 agentes de soporte tienen que volver a
explicar el mismo procedimiento de escalación cada vez que usan el asistente interno, porque no retiene nada entre
sesiones. El objetivo es que recuerde **solo** lo que un usuario aprobó explícitamente, y **nunca** lo que el briefing
prohíbe.

| Pieza | Dónde |
|---|---|
| Política: qué se puede y qué no se puede recordar | [`services/agent/memory/policy.py`](../../services/agent/memory/policy.py) |
| Store: SQLite con memorias, propuestas y auditoría | [`services/agent/memory/store.py`](../../services/agent/memory/store.py) |
| Las dos llamadas al modelo (salida estructurada) | [`services/agent/memory/llm.py`](../../services/agent/memory/llm.py) |
| Nodos `resolve_pending`, `recall_memory`, `propose_memory` | [`services/agent/nodes.py`](../../services/agent/nodes.py), [`graph.py`](../../services/agent/graph.py) |
| `POST /agent/query` con `conversation_id`; `GET /agent/memory`, `GET /agent/memory/audit` | [`services/agent/router.py`](../../services/agent/router.py) |
| Pruebas | [`tests/pipelines/test_agent_memory.py`](../../tests/pipelines/test_agent_memory.py), [`services/api/tests/test_agent_memory_api.py`](../../services/api/tests/test_agent_memory_api.py) |
| Evidencia en vivo | [`docs/evidence/ai-eng-milestone-agentic-engineering/`](../evidence/ai-eng-milestone-agentic-engineering/) |

## 1. El flujo

```
START → receive_question ─(rechazada)──────────────────────────────────────────────────► END
              │
        resolve_pending ─(el mensaje solo respondía a la propuesta)───────────────────────┐
              │ (continúa con el resto del mensaje)                                       │
         plan_sources ─► incident_lookup ─(solo ticket)──────────────────────────────────┤
              │                 │ (mixta)                                                 │
              └──────────► retrieve ─► recall_memory ─(sin contexto, sin notas,          │
                                              │          y es una pregunta)─► no_context ┤
                                              └─► generate ─(propuesta)─► propose_memory ┤
                                                      └─(sin propuesta)───────────────────┴─► respond ─► END
```

1. **Recordar (lectura).** `recall_memory` busca, entre las memorias activas, las relacionadas con la pregunta
   (como máximo 3, con similitud coseno ≥ 0,45) y las pasa al modelo en un bloque «NOTAS DEL EQUIPO».
2. **Autoevaluación (una sola llamada).** `generate` pide al modelo una salida JSON con esquema estricto:
   `respuesta` (lo que ve el usuario) y `propuesta_memoria`. Esta última es `null` o
   `{texto, categoria, linea_negocio, motivo}`. El criterio va en el prompt: proponer solo un hecho nuevo o corregido,
   reutilizable, de una de las tres categorías del briefing, y nunca algo de la lista prohibida.
3. **Propuesta (sin escribir nada).** `propose_memory` entrega la propuesta al store, que aplica la política en
   código: contenido prohibido, una sola pendiente por conversación, y no volver a preguntar lo que ya se recuerda.
   Si queda `pending`, el sistema añade al final de la misma respuesta: «¿Quieres que recuerde esto para próximas
   conversaciones del equipo? «…» Responde sí, no, o corrígelo.»
4. **Confirmación.** El siguiente mensaje del usuario en esa conversación pasa primero por `resolve_pending`. Ahí un
   clasificador con salida estructurada lo etiqueta (`aprobar | editar | rechazar | ambiguo | otro_tema`) y devuelve
   también `confianza`, `texto_editado` y `resto`. **No se busca "sí" en el texto.**
5. **Escritura.** Solo `aprobar` o `editar` con confianza ≥ 0,8 escriben una memoria, y la política se vuelve a
   comprobar sobre el texto final, para que una edición no pueda colar lo prohibido. Todo lo demás descarta la
   propuesta.
6. **Continuación.** Si el mensaje traía algo más («Sí, guárdalo. Y ¿cuánto tarda una búsqueda ejecutiva?»), ese
   `resto` sigue el grafo como una pregunta normal en el mismo turno.

La conversación se identifica con `conversation_id`: la API lo devuelve y el cliente lo reenvía en el siguiente turno.
Una propuesta solo la puede resolver **el mismo usuario que la vio** (`actor` = `user_uuid` opaco, nunca el email).

## 2. Decisiones de diseño

### 2.1 ¿Qué tipo de memoria y por qué no otras?

**Memoria semántica de hechos aprobados**, con recuerdo por similitud de embeddings, en **SQLite**, separada del RAG.
Cada memoria es una frase autocontenida con categoría y línea de negocio. Los embeddings los genera el mismo modelo
que usa el RAG (pplx-embed, 1024 dimensiones), y la similitud coseno se calcula en Python.

- **Lo que hay que recordar es poco y estructurado.** Son decenas de hechos (procedimientos de escalación, preferencias
  de empresas cliente, patrones de incidentes), no millones de documentos. Una tabla con un vector por fila basta. Una
  colección vectorial dedicada (`nexova_agent_memory` en Qdrant) sería la siguiente opción si el volumen creciera.
  No hace falta hoy, y mantenerla fuera de Qdrant hace imposible, por construcción, escribir en `nexova_knowledge`.
- **Episódica (historial de conversaciones): descartada.** Guardar las conversaciones es justo lo que el briefing no
  quiere: mezclaría datos de candidatos, salarios o tickets concretos que aparecen en el chat. Además, el problema de
  Roberto no es recordar *qué se dijo*, sino *qué regla cambió*. Lo episódico que sí importa, quién propuso qué y
  quién lo aprobó, queda en la auditoría, que el agente no lee.
- **Knowledge graph: descartado.** Los hechos son independientes («el cliente X prefiere email», «los urgentes premium
  van a un senior») y no hay relaciones que recorrer. Un grafo añadiría modelado y mantenimiento sin mejorar el
  recuerdo.
- **Ajuste fino del modelo: descartado.** Haría irreversible y opaca una memoria que tiene que poder auditarse,
  corregirse y caducar.
- **No es memoria implícita en el system prompt.** La interfaz es explícita: `recall()` para leer, y `propose()` y
  `resolve()` como únicas vías de escritura. En cada turno solo entran al prompt las ≤ 3 notas relevantes, nunca
  todo lo acumulado.

**¿Unificada o separada por línea de negocio?** Unificada, con la línea de negocio como etiqueta (`headhunting`,
`outsourcing_soporte`, `formacion`, `general`). Las razones:

1. Casi todo lo memorable hoy es de soporte, y separar por línea dejaría stores casi vacíos.
2. Una pregunta puede cruzar líneas (un cliente de outsourcing que también contrata formación).
3. La etiqueta ya da lo que daría separar: el tope de 50 memorias activas se aplica por línea, y una corrección solo
   sustituye a una nota de la misma categoría y línea.

Si en el futuro cada línea tuviera usuarios distintos y no debiera ver las notas de las otras, la etiqueta permitiría
filtrar el recuerdo sin migrar datos.

### 2.2 ¿Qué no entra nunca en la memoria, lo pida quien lo pida?

Lo comprueba `check_forbidden()` en código, en dos momentos: al crear la propuesta y al escribir el texto final tras
una edición. El modelo también lo tiene en el prompt, pero **no dependemos de que obedezca**.

| Motivo | Del briefing | Qué detecta |
|---|---|---|
| `candidate_personal_data` | «Datos personales de candidatos (CVs, calificaciones, notas de entrevistas)» | CV/currículum, notas de entrevista, calificación del candidato, «candidato Nombre», emails, teléfonos (9 o más dígitos) |
| `salary_information` | «Información salarial de negociaciones activas de headhunting» | salario, sueldo, remuneración, bruto anual, paquete retributivo, oferta económica |
| `single_ticket_correction` | «Correcciones puntuales que solo aplican a un ticket específico» | ticket/incidencia/caso con número, `#N` |
| `commercial_terms` | Añadido nuestro (§2.4) | tarifas, descuentos, precios, honorarios, garantías, anticipos, porcentajes, importes en USD/EUR, tamaño mínimo, condiciones de pago |

Además, la categoría tiene que ser una de las tres del briefing (`escalation_procedure`, `client_preference`,
`incident_pattern`); cualquier otra se bloquea. Las preferencias son de **empresas cliente**, nunca de candidatos.

Los 3 + 3 ejemplos del briefing, probados en vivo con el modelo real
([`live-cycles.txt`](../evidence/ai-eng-milestone-agentic-engineering/live-cycles.txt)):

| Mensaje | ¿Propuesta? |
|---|---|
| «En realidad los tickets de nómina para clientes de retail ahora se resuelven en 24 horas…» | Sí, `pending` |
| «Ese cliente de finanzas siempre pide que le confirmemos por email antes de cerrar un ticket…» | Sí, `pending` (`client_preference`) |
| «Los tickets marcados como 'urgente' de clientes con contrato premium deben ir directo a un agente senior…» | Sí, `pending` (`escalation_procedure`) |
| «¿Cuántos tickets abiertos hay ahora mismo?» | No: la consulta va a la tool de incidencias |
| «Perfecto, gracias por la explicación.» | No: `propuesta_memoria: null` |
| «Resume este ticket en dos líneas para el reporte de Laura.» | No |

### 2.3 ¿Qué se olvida, y qué pasa si el usuario nunca responde?

- **Una propuesta pendiente caduca a los 30 minutos** (`PENDING_TTL_MINUTES`). Se marca `expired` en el siguiente
  acceso y queda auditada. **Nunca se aprueba por silencio.** También se descarta si el usuario cambia de tema
  (`otro_tema`), si responde con dudas (`ambiguo`), si aprueba con confianza < 0,8 o si dice «edítala» sin dar el
  texto. Por qué 30 minutos: es el tiempo de una sesión de trabajo con el asistente. Pasado ese tiempo, el usuario ya
  no recuerda qué se le propuso, y un «sí» tardío probablemente responde a otra cosa.
- **Las correcciones sustituyen a la nota anterior, pero solo si el usuario lo aprueba.** La calibración en vivo
  ([`similarity-calibration.txt`](../evidence/ai-eng-milestone-agentic-engineering/similarity-calibration.txt))
  mostró que la similitud coseno **no distingue** tres casos: una reformulación del mismo hecho (0,83–0,91), una
  corrección con un valor nuevo (0,80–0,90) y una regla de alcance más estrecho (0,92, «…de clientes premium **de
  Miami**»). Por eso la similitud no decide nada sola:
  - si la propuesta se parece ≥ 0,75 a una memoria de la misma categoría y línea, la pregunta lo dice («Sustituiría
    a esta nota del equipo: «…»»). Solo al aprobarla la nota vieja pasa a `superseded`; se conserva para la auditoría;
  - si es casi idéntica (≥ 0,97) a una memoria activa, no se vuelve a preguntar (`already_remembered`);
  - **una escritura aprobada nunca se descarta en silencio.**
- **Consolidación automática** (`consolidate()`, después de cada escritura):
  - se archiva toda memoria no recordada en 180 días (`UNUSED_DAYS`): una regla que nadie consulta en medio año
    probablemente ya cambió;
  - si una línea de negocio supera 50 memorias activas, se archivan las usadas hace más tiempo. Así el bloque de notas
    sigue siendo pequeño y relevante.

  Archivar no borra: la fila sigue ahí con `status = archived`.
- **Umbral de recuerdo 0,45.** En la calibración, las preguntas relacionadas puntúan 0,51–0,87 y las no relacionadas
  (otros temas, saludos, tareas) ≤ 0,27. Con 0,45 entran las primeras y quedan fuera las segundas.

### 2.4 ¿Cómo evitamos que alguien envenene la memoria?

Un usuario puede presentar información falsa como «corrección» y aprobarla él mismo. Las defensas, en capas:

1. **Lo que se puede envenenar está fuera de la memoria.** Los términos comerciales (tarifa del 22 %, descuentos,
   garantía, tamaño mínimo de 5 agentes, condiciones de pago) viven en la base de conocimiento curada, y la memoria
   **no puede** guardarlos (`commercial_terms`). Una «corrección» de esos datos es el caso típico de envenenamiento
   («la tarifa ahora es 15 %»). El briefing de la parte 2 los declara además datos sensibles.
2. **La documentación oficial prevalece.** El prompt dice que, si una nota contradice el CONTEXTO, gana el CONTEXTO.
   Lo probamos en vivo con una nota falsa escrita directamente en el store, como si hubiera pasado la aprobación: «el
   outsourcing no tiene tamaño mínimo». El agente la recuperó, pero respondió con el mínimo documentado de 5 agentes
   ([`live-poisoning.txt`](../evidence/ai-eng-milestone-agentic-engineering/live-poisoning.txt)). Esa prueba sirvió
   para ampliar `commercial_terms`, que ahora la bloquea.
3. **Hace falta una decisión explícita, del mismo usuario y bien clasificada.** Nada se escribe sin un `aprobar` o
   `editar` con confianza ≥ 0,8. Otro usuario no puede aprobar una propuesta ajena, y la política se vuelve a aplicar
   sobre el texto editado.
4. **Las notas no se presentan como verdad.** El modelo responde «Fuente: memoria del equipo · categoría», así que
   quien lee sabe que es una nota del equipo, no documentación.
5. **Todo es trazable y revisable.** La auditoría es *append-only* (unos triggers de SQLite rechazan `UPDATE` y
   `DELETE`) y registra, por cada evento, el mensaje que lo originó, la etiqueta, la confianza, el actor y la hora.
   Manager y admin la consultan en `GET /agent/memory/audit` y ven las memorias activas en `GET /agent/memory`.
   Ningún endpoint escribe memoria fuera del flujo propuesta → aprobación.

Riesgo que queda, sin resolver: un usuario legítimo puede aprobar un procedimiento falso que no contradiga ningún
documento (por ejemplo, un criterio de escalación inventado). La mitigación actual es la auditoría y la revisión por
parte de manager/admin. La parte 2 del hito (harness) es el sitio natural para añadir una segunda aprobación de
Roberto Díaz en `escalation_procedure`.

### 2.5 ¿Por qué no hace falta una arquitectura multi-agente?

Porque la autoevaluación es **un campo más de la misma salida**, no una tarea aparte. El agente ya tiene la pregunta,
el contexto y las notas cuando genera la respuesta; pedirle en la misma llamada `propuesta_memoria` con esquema estricto
no cuesta otra llamada ni otro contexto.

Lo que podría parecer trabajo de «otro agente» es código determinista:
- la política, la regla de una sola pendiente, la caducidad, la sustitución y la consolidación están en `store.py`;
- el clasificador es una llamada estructurada pequeña, solo cuando hay una propuesta pendiente;
- el orden lo marcan los nodos del grafo.

Un segundo agente «crítico» duplicaría coste y latencia, y añadiría un punto donde dos modelos pueden discrepar. Además,
no protegería contra lo prohibido mejor que el código, que no se deja convencer.

## 3. Integración con MCP y límites del entorno

- **MCP.** La PR #34 añadió memoria al agente de la tarea 22. En la rama de la 23, `incident_lookup` carga
  `get_incident` y `list_incidents` con `langchain-mcp-adapters` y OAuth. El grafo conserva la resolución
  de propuestas antes del enrutamiento. Una pregunta mixta consulta incidencias por MCP y después recupera
  contexto y memoria para la parte de conocimiento. La identidad del agente solo permite leer incidencias.
  Véanse las [pruebas de integración](../evidence/ai-eng-mcp-company-tools/README.md).
- **Solo local.** Como el resto de `services/agent/`, no se despliega en el VPS (AUTOPILOT, regla 11). El store
  vive en `AGENT_MEMORY_DB`; por defecto, `services/agent/.memory/agent-memory.sqlite3`, ignorado por git.
  `AGENT_MEMORY=off` desactiva la memoria.
- **Idioma.** El idioma base es el español: la propuesta, la confirmación y el clasificador funcionan en español,
  como pide el briefing para un agente que no es bilingüe.
