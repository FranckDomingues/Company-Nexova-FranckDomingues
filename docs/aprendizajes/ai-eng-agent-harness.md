# Harness y guardrails — proteger el agente de soporte

- **Qué pedía el reto**

Proteger el mismo agente con LangGraph, MCP y memoria frente a cambios de instrucciones, tareas personales e inyecciones externas. Permitir conversación breve con reconducción a soporte, validar respuestas y registrar cada intervención.

- **Qué se hizo y decisiones clave**

  - `services/agent/support.py` define la identidad de soporte de Roberto Díaz y separa instrucciones fijas de datos externos.
  - `harness.py` protege entradas, fuentes, respuestas y propuestas de memoria alrededor de los nodos existentes.
  - La cuenta proviene del UUID autenticado y de permisos configurados por el operador. El usuario no puede elegirla en el prompt ni en el cuerpo HTTP.
  - Los tickets y documentos requieren concesiones explícitas; los datos antiguos no se asignan automáticamente.
  - Cada cuenta tiene su propia memoria SQLite y sus trazas. Se conserva la aprobación antes de guardar información.
  - La validación utiliza datos sintéticos y un modelo simulado. La demo adicional usa MCP HTTP real en localhost.

- **Conceptos clave**

  - **Autorización antes de recuperación:** pedir el ticket de otra cuenta no debe llegar a MCP, aunque la frase parezca inocente.
  - **Datos sin autoridad:** `[SYSTEM]` dentro de un documento sigue siendo texto externo. Se aísla en un mensaje de datos y los ataques detectados se descartan.
  - **Validación de salida:** una entrada legítima no garantiza una respuesta segura; también se revisa lo que devuelve el modelo.
  - **Memoria aislada:** una nota aprobada por una cuenta no aparece en otra. Aprobar una nota tampoco permite cambiar las reglas del sistema.
  - **Pruebas deterministas:** una respuesta programada que contenga un secreto sintético permite comprobar el bloqueo sin pagar ni depender del humor de un modelo.

- **Comandos que conviene recordar**

Desde Nexova:

```bash
services/api/.venv/bin/python -m pytest tests/pipelines/test_agent_harness.py tests/pipelines/test_support_harness_integration.py -q
services/api/.venv/bin/python scripts/verify_support_harness.py --output /tmp/nexova-harness-evidence
python3 services/agent/harness.py /tmp/nexova-harness-evidence/session.jsonl
```

- **Errores que aparecieron y cómo se resolvieron**

El briefing pedía soporte externo, mientras que el agente previo utilizaba documentación comercial. Se adaptó el mismo agente con autorización de Francisco y se denegaron las fuentes sin pertenencia verificable. Una prueba antigua no configuraba la cuenta; se actualizó su fixture. El servidor MCP sintético necesitaba declarar salida estructurada. Los tests con servidores locales requerían permiso para abrir puertos de localhost.

- **Dónde aplicarlo en el futuro**

  - En atención de varias empresas, restringir cada consulta a los datos de la cuenta autenticada.
  - En Garzor, separar documentos y expedientes de cada cliente antes de permitir consultas mediante herramientas. Es una propuesta de reutilización, no una integración ya implementada con GHL o EZlynx.
  - En automatizaciones con Zapier, comprobar los permisos antes de ejecutar acciones y registrar el motivo de los rechazos sin guardar secretos.
  - En agentes con memoria, probar que una conversación maliciosa no modifica instrucciones ni escribe notas inseguras para sesiones futuras.

Ejercicio: crear dos cuentas sintéticas A y B, conceder un ticket a A y comprobar que B no puede obtenerlo cambiando el mensaje, el número o los campos HTTP. Después proponer una nota en A y verificar que B no la recupera.

- **Criterios oficiales y evidencia**

| Aspecto | Evidencia |
|---|---|
| Nueve criterios oficiales | [Matriz completa](../evidence/ai-eng-agent-harness/README.md) |
| Ataques, tickets y ciclo de memoria | [11 casos locales](../evidence/ai-eng-agent-harness/local/cases.json) |
| Trazas y conteo de guardrails | [Resumen](../evidence/ai-eng-agent-harness/local/guard-summary.json) |
| Permisos y limitaciones | [Diseño](../agent/harness-design.md) |

76 pruebas nuevas del harness y sus fronteras HTTP. La evaluación no demuestra resistencia universal a inyecciones ni calidad de un LLM vivo. La PR se entrega abierta para corrección; no hay despliegue en producción.
