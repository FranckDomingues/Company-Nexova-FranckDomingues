# Tech Context — Nexova Monorepo

## Estado verificado
Monorepo de plantilla 4Geeks, con documentación de carpetas y algunos artefactos de ejemplo; no asumir una aplicación completa en funcionamiento ni tests globales disponibles. No hay runner de workspace en la raíz según el README de la plantilla. `company-choice.md` registra una visión, no implementación.

## Arquitectura de carpetas (obligatoria)
- `uis/website/`: sitio público, en la ruta web `/`.
- `uis/backoffice/`: aplicación interna separada, cuando se cree.
- `services/`: APIs y backend (la plantilla favorece un backend FastAPI centralizado cuando aplique).
- `data/`: datasets, procesamiento y evaluación.
- `agents/`, `skills/`, `mcps/`: código de producto para agentes e integraciones futuras.
- `.agents/rules/`, `.agents/skills/`: instrucciones para agentes de programación; **no** código de producto.
- `memory-bank/`: contexto persistente; `AGENTS.md`: contrato de colaboración.
No crear directorios paralelos `frontend/`, `backend/`, `app/` ni duplicar una ubicación existente.

## Decisiones técnicas vigentes
1. Preservar la estructura de la plantilla y leer los README correspondientes antes de modificar carpetas.
2. Este milestone produce documentos, configuración y una skill de validación documental; sin instalar dependencias ni cambiar la aplicación de muestra.
3. Para código futuro, elegir stack y contratos solo después de un requerimiento concreto; FastAPI es orientación de plantilla, no un servicio desplegado.
4. Commits solo en feature branch; revisión mediante PR, sin merge automático.
5. Seguridad: no incluir secretos, tokens, PII ni datos de clientes reales en prompts, logs, capturas o repositorio público.

## Discrepancia conocida de fuentes
La evaluación del profesor establece que debe prevalecer `4GeeksAcademy/ai-engineering-syllabus/content/contexts/00-general-contexts/nexova-BRIEFING.es.md` (Valencia, España + Miami, Florida). `BRIEFING.md` reproduce ahora esa fuente oficial. Los archivos `CONTEXT.md` anteriores no son la autoridad para este hito.

## Validación disponible
La skill `.agents/skills/milestone-audit/SKILL.md` define comprobaciones manuales reproducibles usando búsqueda, existencia de archivos y Git. No afirmar que pruebas de software o CI han pasado sin ejecutarlas.

## Tarea 23 · Integración local de herramientas

En la rama de MCP, `services/agent/tools/incidents.py` consume únicamente las lecturas de
`mcps/company-tools/` mediante Streamable HTTP y OAuth de Keycloak. El servidor valida el JWT con MCP Auth
y conecta con los servicios existentes en `services/api/`. La memoria aprobada de la PR #34 sigue en SQLite,
separada del índice de conocimiento de Qdrant. El perfil de desarrollo `mcp` y las credenciales efímeras de
demostración quedan fuera de producción. [Contratos y permisos](../mcps/company-tools/README.md).

## Tarea 25 · Soporte con harness, solo local

`services/agent/support.py` adapta el mismo grafo al soporte de Roberto Díaz; el endpoint comercial previo conserva su contrato. La factory HTTP siempre aplica `SupportHarness`. El manifiesto `AGENT_SUPPORT_ACCESS_FILE`, administrado por el operador, relaciona UUIDs autenticados con tickets y documentos permitidos. Sin asignación, no hay acceso a fuentes ni memoria. Los listados globales se rechazan. Memoria SQLite y trazas se particionan por cuenta; no se importan notas globales antiguas.

`harness.py` valida entradas, fuentes, salidas y propuestas de memoria y agrega eventos de bloqueo por sesión. Las trazas protegidas no guardan textos ni excepciones. El aislamiento se valida con datos sintéticos; disponer de documentos y permisos reales revisados sigue siendo requisito para una futura exposición externa. [Diseño](../docs/agent/harness-design.md).
