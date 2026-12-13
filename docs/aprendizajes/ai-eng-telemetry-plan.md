# Diseño del plan de telemetría

- **Qué pedía el reto:** responder al RFI de gestión con un plan de telemetría antes de instrumentar nada. El plan debe incluir:
  - las 5 métricas obligatorias del BRIEFING y un catálogo amplio (negocio + técnico);
  - un Event Envelope común;
  - un allowlist por evento;
  - el tratamiento de la PII;
  - stream/batch justificado por urgencia, throttle/debounce, y riesgos y exclusiones;
  - además, `event-schemas.json` validable.
- **Qué se hizo y decisiones clave:**
  - `docs/telemetry/telemetry-plan.md`: 34 eventos (5 obligatorios + 29 identificados) en 7 categorías. El flujo de inventario tiene 11 puntos de instrumentación con fichero y ruta reales. Cada evento tiene su ficha con la frase hipótesis → decisión.
  - `docs/telemetry/event-schemas.json`: JSON Schema draft-07.
    - Un `oneOf` con un esquema por evento; cada esquema cierra el envelope y `properties` con `additionalProperties: false`, que es el allowlist.
    - Regla `if/then` que obliga a `currency` a seguir la `office`.
    - Un ejemplo válido por evento.
  - `docs/telemetry/check_event_schemas.py`: valida el esquema, los ejemplos y 9 casos negativos (clave fuera del allowlist, moneda incoherente, categoría que no es del BRIEFING…). También comprueba que el catálogo del Markdown, los allowlists y el ejemplo coinciden con el JSON.
  - Los obligatorios usan literalmente los nombres y campos del BRIEFING. Donde la app aún no guarda el dato (programa, costo unitario, categorías, umbral en servidor), el esquema lo exige igual y la sección 11 del plan lo deja como prerrequisito P1–P9, sin inventar valores.
  - `inbound_order_created` y `outbound_order_created` van en **batch**, porque Elena planifica cada semana. Sus derivados urgentes (`kit_cost_variance_detected`, `stock_threshold_triggered`) los calcula la API en el momento y van en **stream**.
  - `direct_stock_edit_rejected` conserva las seis claves del BRIEFING, pero pueden valer `null` si el intento no apunta a un producto existente; `target_resolved` lo indica.
- **Conceptos clave:**
  - *Regla de oro:* sin hipótesis y decisión no hay evento. Por eso se descartaron `stock_depleted` (pasó a ser `is_depleted`), `product_viewed` y `user_profile_updated`.
  - *Allowlist cerrado:* se construye `properties` desde la lista, nunca desde `model_dump()`. Ejemplo: `assigned_to` (nombre del destinatario) jamás sale; se usa `recipient_type`.
  - *Seudonimización (revisado en la 08):* el plan proponía `userId` = HMAC; la decisión final fue usar el id interno `user_uuid` (no es PII), y el validador lo comprueba. Texto original: `userId` = HMAC estable calculado en la API. `account_key`/`client_ip_key` de `user_login_failed` usan una clave diaria para contar intentos sin identificar a nadie.
  - *Stream vs. batch por urgencia:* ¿alguien tiene que actuar mientras pasa? Ejemplos: material agotado, sobrecoste, ataque, caída.
  - *Throttle por agregación:* `api_latency_recorded` es un agregado de 60 s por ruta, no un evento por petición, porque el VPS tiene 957 MB.
  - *Telemetría ≠ auditoría:* el stock se calcula con las tablas de órdenes, nunca con eventos.
- **Comandos que conviene recordar:**
  - `cd services/api && env -u VIRTUAL_ENV uv run --with jsonschema python ../../docs/telemetry/check_event_schemas.py`
- **Errores que aparecieron y cómo se resolvieron:**
  - `jsonschema` no está en las dependencias de la API. Se usó `uv run --with jsonschema` para no tocar el lockfile, que es una ruta protegida.
  - La plantilla «tomar la decisión de …» producía frases como «decisión de decidir…». Se reescribieron esas decisiones.
  - Se hizo una prueba de mutación para confirmar que el checker no aprueba todo: con un campo obligatorio quitado y una entrega cambiada en el Markdown, falla con exit 1.
- **Dónde aplicarlo en el futuro:**
  - La tarea de captura implementa P1–P9 y un emisor que valide contra este mismo `event-schemas.json`.
  - La de pipeline añade un outbox para no perder eventos obligatorios.
  - La de reporte agrega por `office`/`programme_id` y nunca suma EUR con USD.
- **Criterios oficiales y evidencia:**

| Criterio | Evidencia |
|---|---|
| Métricas obligatorias presentes y bien identificadas | Plan §2 (nombres y seis campos del BRIEFING); el checker exige el conjunto exacto y los campos obligatorios |
| Cobertura técnica y de negocio amplia | 34 eventos en 7 categorías (plan §4); 11 puntos en el flujo de inventario (plan §3) |
| Hipótesis y decisión por evento | Columna «Frase» del catálogo y ficha de cada evento; `x-hypothesis`/`x-decision` no vacíos (checker) |
| Envelope consistente | Plan §5; los 34 esquemas exigen los mismos campos con `additionalProperties: false` (checker) |
| Allowlist por evento | «Allowlist de `properties`» en cada ficha = `x-allowlist` = claves del esquema (checker) |
| `event-schemas.json` válido y consistente | `docs/evidence/ai-eng-telemetry-plan/schema-check.txt` («ALL CHECKS PASSED») |
| Stream/batch justificado por urgencia | Plan §8 y «Entrega» en cada ficha (`x-delivery-reason`) |
| PII identificada y anonimizada | Plan §10 y «PII» en cada ficha; caso negativo `assigned_to` rechazado |
| Riesgos y exclusiones con razón | Plan §12: 11 eventos descartados con motivo, datos no capturados y riesgos con mitigación |
| Precisión suficiente para instrumentar | Cada ficha trae disparador, fichero/función, tipos, obligatoriedad y ejemplo; prerrequisitos P1–P9 (plan §11) |
