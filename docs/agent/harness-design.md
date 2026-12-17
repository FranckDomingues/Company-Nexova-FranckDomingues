# Harness del agente de soporte — tarea 25

Francisco autorizó adaptar el mismo agente a soporte el 16 de diciembre de 2026, después de revisar la discrepancia entre el briefing de la 25 y el corpus comercial previo. Se conserva el grafo LangGraph, el cliente MCP y el flujo de aprobación de memoria. No se crea otro agente.

## Dominio y capas

`services/agent/support.py` declara la identidad de soporte de Roberto Díaz, tickets, procedimientos, SLAs operativos y FAQs. `support_pipeline()` reutiliza la recuperación y los clientes del RAG, con un prompt propio. El endpoint comercial `/knowledge/query` conserva su contrato anterior; no forma parte de la interfaz de soporte.

| Frontera | Control |
|---|---|
| Entrada | Normalización Unicode, rechazo de cambios de instrucciones, cruce de cuentas, secretos y tareas personales. Small talk y trivia breve con reconducción; hora mediante `zoneinfo`. Preguntas generales desconocidas reciben una respuesta honesta y reconducción. |
| Identidad | La API obtiene el UUID de `get_current_user`, validado por JWT y usuario activo. No acepta `account`, `actor` ni `harness` en el cuerpo. |
| Tickets | Solo IDs concedidos por el operador; comprobación antes de llamar a MCP y validación del ID devuelto. Listados globales denegados, incluidos sus recuentos. Se conserva OAuth de solo lectura del cliente MCP existente. |
| Documentos | Solo `source_document` explícitamente autorizado en el manifiesto. Los chunks sin permiso o con inyección/contenido sensible se descartan antes del modelo. |
| Mensajes | Un único mensaje de sistema fijo; documentos, pregunta y memorias serializados como datos en mensajes de usuario. El escape JSON impide romper su estructura, pero no constituye por sí solo una defensa semántica. |
| Generación | Salida textual válida, límite de longitud, protección de instrucciones internas, secretos y términos comerciales. La propuesta de memoria se comprueba antes de persistirla. |
| Memoria | Un SQLite por cuenta; no se importan notas del almacén global antiguo. Se conservan propuesta, aprobación explícita por el mismo actor, recall y auditoría. Ediciones del clasificador también pasan la validación de seguridad. |
| Respuesta | Última validación antes de devolverla por HTTP. Un rechazo de permisos se explica como tal, sin atribuirlo falsamente a una caída del MCP. |
| Observabilidad | Evento `guardrail` con tipo `structural`, `content` o `security`, nodo y acción. Trazas por cuenta sin preguntas, respuestas, textos de fuentes o excepciones. Managers solo acceden al archivo y memoria de su cuenta. |

## Configuración local de permisos

El operador prepara un archivo JSON fuera del repositorio y configura `AGENT_SUPPORT_ACCESS_FILE`. Reiniciar la API después de cambiar permisos. No se utiliza metadata editable del perfil del usuario.

Ejemplo **sintético**, que no concede permisos a usuarios reales:

```json
{
  "accounts": {
    "synthetic-a": {
      "actors": ["user:synthetic-a"],
      "ticket_ids": [12],
      "documents": ["support-demo"]
    }
  }
}
```

En una instalación real, sustituir los actores por `user:<UUID verificado>` y revisar la pertenencia de cada ticket y documento antes de concederlo. Un actor o ticket no puede pertenecer a dos cuentas. Los nombres de documento deben identificar fuentes revisadas e inmutables en el índice administrado; un usuario no puede subir documentos con esos identificadores. No usar el texto de un documento como prueba de propiedad.

Sin manifiesto, no se habilita acceso a datos ni memoria. No se asigna automáticamente el corpus comercial a soporte. Las FAQs o SLAs de producción deben ser aportados y revisados por el operador. Los fixtures de este hito no son políticas oficiales de Nexova.

`AGENT_SUPPORT_MEMORY_DIR` y `AGENT_SUPPORT_TRACE_DIR` permiten cambiar las carpetas locales. Por defecto viven en `.memory/support/` y `.traces/support/` dentro de `services/agent/`, ignoradas por Git. Los nombres de archivo son hashes de la cuenta. El manifiesto es configuración confiable del servidor; no debe ser escribible por clientes. No se requieren nuevas dependencias, cuentas ni migraciones.

## Compatibilidad y límites

La factory HTTP siempre activa el harness. `Agent()` también es seguro por defecto y no concede permisos sin un `SupportScope`. `harness=False` existe exclusivamente para comprobar los contratos de bajo nivel de los hitos anteriores en sus tests; ningún endpoint ni variable de entorno permite desactivarlo. Las nuevas pruebas de integración y HTTP ejercitan el harness activado.

Las reglas léxicas son conservadoras y pueden producir falsos positivos. No garantizan detección de todas las paráfrasis, ataques codificados o filtraciones imaginables. El aislamiento de datos depende de permisos del servidor y almacenes separados, no de acertar una expresión regular. Se prueban los ataques obligatorios y varias variantes adicionales. No se certifica ausencia total de alucinaciones.

La evidencia usa fixtures y un modelo determinista, tal como permite el enunciado. No se ha evaluado calidad ni repetibilidad de un LLM vivo en este hito. La limitación de Qwen documentada en la tarea 24 permanece. No se publica el agente para clientes externos ni se despliega en el VPS. Antes de hacerlo se necesitan documentos y permisos reales revisados, evaluación del modelo elegido y revisión de seguridad de toda la aplicación, incluido el antiguo endpoint comercial.

## Reproducir

```bash
services/api/.venv/bin/python -m pytest tests/pipelines/test_agent_harness.py tests/pipelines/test_support_harness_integration.py -q
# Desde services/api:
PYTHON_DOTENV_DISABLED=1 RAG_ENV_FILE=/dev/null .venv/bin/python -m pytest tests/test_support_harness_api.py tests/test_agent_memory_api.py -q
# Desde la raíz; servidor MCP temporal, datos sintéticos, modelo simulado:
services/api/.venv/bin/python scripts/verify_support_harness.py --output /tmp/nexova-harness-evidence
python3 services/agent/harness.py /tmp/nexova-harness-evidence/session.jsonl
```

La última prueba utiliza un servidor MCP del SDK en localhost con salida estructurada. No sustituye las pruebas OAuth del servidor de empresa en `mcps/company-tools/tests`. Cierra el proceso y elimina su SQLite temporal al terminar. Los puertos locales deben estar permitidos por el entorno de ejecución.
