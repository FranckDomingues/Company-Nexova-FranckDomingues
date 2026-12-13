"""Build docs/telemetry/event-schemas.json and docs/telemetry/telemetry-plan.md from one specification.

The event catalogue below (EVENTS) is the single source of truth. The narrative of the plan lives in
telemetry-plan.template.md, whose <!-- GENERATED:CATALOG --> and <!-- GENERATED:SHEETS --> placeholders are
filled from EVENTS. Edit this file or the template, never the two outputs, then run:

    python3 docs/telemetry/build_telemetry_docs.py
    (cd services/api && env -u VIRTUAL_ENV uv run --with jsonschema python ../../docs/telemetry/check_event_schemas.py)
"""
import json
import uuid
from pathlib import Path

SCHEMA_VERSION = "1.0.0"
UUID_RE = "^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"

# ---------------------------------------------------------------- shared property schemas
def nullable(schema):
    s = dict(schema)
    t = s.get("type")
    if "enum" in s:
        s["enum"] = list(s["enum"]) + [None]
    if t:
        s["type"] = [t, "null"] if isinstance(t, str) else list(t) + ["null"]
    return s

OFFICE = {"type": "string", "enum": ["valencia", "miami"]}
CURRENCY = {"type": "string", "enum": ["EUR", "USD"]}
CATEGORY = {"type": "string", "enum": ["training_kit", "certification", "onboarding_equipment"]}
PROGRAMME = {"type": "string", "pattern": "^[a-z0-9]+(-[a-z0-9]+)*$", "maxLength": 64}
POS_INT = {"type": "integer", "minimum": 1}
NONNEG_INT = {"type": "integer", "minimum": 0}
MINOR = {"type": "integer", "minimum": 0}
ROLE = {"type": "string", "enum": ["admin", "manager", "user"]}
LANG = {"type": "string", "enum": ["es", "en"]}
METHOD = {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]}
ROUTE_TEMPLATE = {"type": "string", "pattern": "^/[a-z0-9_/{}-]*$", "maxLength": 120}
SECTION = {"type": "string", "enum": [
    "login", "register", "forgot_password", "reset_password", "products", "inbound_order",
    "outbound_order", "order_history", "profile", "change_password", "suppliers", "incidents",
    "incidents_analysis", "other"]}
FORM = {"type": "string", "enum": ["inbound_order", "outbound_order", "product_create"]}
FIELD_NAME = {"type": "string", "pattern": "^[a-z][a-z0-9_]*$", "maxLength": 40}
FIELDS = {"type": "array", "items": FIELD_NAME, "maxItems": 12, "uniqueItems": True}
ACCOUNT_KEY = {"type": "string", "pattern": "^ak_[0-9a-f]{16}$"}
IP_KEY = {"type": "string", "pattern": "^ip_[0-9a-f]{16}$"}
SUPPRESSED = {"type": "integer", "minimum": 0}

# Spanish descriptions of the shared fields.
D = {
    "office": "Oficina dueña del producto/orden, normalizada a minúsculas (`Valencia`→`valencia`).",
    "product_id": "Identificador del producto (`inventory_assets.id`).",
    "product_category": "Categoría del BRIEFING del producto.",
    "programme_id": "Slug del programa al que pertenece el material (ej. `ventas-b2b`).",
    "quantity": "Unidades de la orden.",
    "currency": "Moneda de la oficina: `EUR` si `office=valencia`, `USD` si `office=miami`. Nunca se convierte.",
}


def P(name, schema, required=True, desc=None):
    return {"name": name, "schema": schema, "required": required, "desc": desc or D.get(name, "")}


def inventory_core(quantity_desc=None, nullable_target=False):
    """The six BRIEFING-mandated inventory properties."""
    n = nullable if nullable_target else (lambda s: s)
    return [
        P("office", n(OFFICE)),
        P("product_id", n(POS_INT), desc=D["product_id"] + (" `null` si el intento no apunta a un producto existente." if nullable_target else "")),
        P("product_category", n(CATEGORY)),
        P("programme_id", n(PROGRAMME)),
        P("quantity", {"type": ["integer", "null"]} if nullable_target else POS_INT,
          desc=quantity_desc or D["quantity"]),
        P("currency", n(CURRENCY)),
    ]


def currency_rule(nullable_office=False):
    rules = [
        {"if": {"properties": {"office": {"const": "valencia"}}}, "then": {"properties": {"currency": {"const": "EUR"}}}},
        {"if": {"properties": {"office": {"const": "miami"}}}, "then": {"properties": {"currency": {"const": "USD"}}}},
    ]
    if nullable_office:
        rules.append({"if": {"properties": {"office": {"type": "null"}}}, "then": {"properties": {"currency": {"type": "null"}}}})
    return rules


# ---------------------------------------------------------------- event catalogue
EVENTS = []


def E(**kw):
    kw.setdefault("rules", [])
    kw.setdefault("user", "required")      # required | null | nullable
    kw.setdefault("session", "required")   # required | null | nullable
    kw.setdefault("pii", "No contiene PII: solo identificadores de catálogo y enumeraciones.")
    EVENTS.append(kw)


INV_EX = {"office": "valencia", "product_id": 12, "product_category": "certification",
          "programme_id": "ventas-b2b", "quantity": 40, "currency": "EUR"}

# --- mandatory (BRIEFING section 3) ---------------------------------------------------
E(event_type="inbound_order_created", category="inventario", classification="obligatorio", source="backoffice_web",
  trigger="Llega un nuevo lote de material desde un proveedor: el backoffice recibe 201 de `POST /inventory/orders/inbound` (la orden ya está confirmada en `inventory_asset_entries`).",
  where="`uis/backoffice/inventory/src/views/inbound.ts`, tras la respuesta 201, con `track()`; los datos salen de la respuesta (`id`, `currency`, `unit_cost_minor`, `stock_after`) y del producto seleccionado.",
  hypothesis="cuánto material se produce o compra, para qué programa y con qué costo",
  decision="planificar la producción de material según la demanda esperada de matrículas (Elena)",
  delivery="batch", delivery_reason="La planificación de producción de Elena es semanal; una carga horaria basta. La detección de sobrecoste no depende de este evento: la calcula la API en el momento y emite `kit_cost_variance_detected` (stream).",
  props=inventory_core() + [
      P("order_id", POS_INT, desc="Id de la orden de entrada (`inventory_asset_entries.id`)."),
      P("supplier_id", POS_INT, desc="Id del proveedor en el directorio de proveedores (`/suppliers`). Nunca el nombre en texto libre."),
      P("unit_cost_minor", MINOR, desc="Costo unitario en unidades menores (céntimos/centavos) de `currency`."),
      P("total_cost_minor", MINOR, desc="`unit_cost_minor × quantity`, en unidades menores."),
      P("stock_after", NONNEG_INT, desc="Stock del producto tras aplicar la orden."),
  ],
  rules=currency_rule(),
  example={**INV_EX, "order_id": 301, "supplier_id": 4, "unit_cost_minor": 1250, "total_cost_minor": 50000, "stock_after": 58})

E(event_type="outbound_order_created", category="inventario", classification="obligatorio", source="backoffice_web",
  trigger="Se entrega un kit o certificado a un cliente, candidato, consultor o agente: el backoffice recibe 201 de `POST /inventory/orders/outbound`.",
  where="`uis/backoffice/inventory/src/views/outbound.ts`, tras la respuesta 201, con `track()`.",
  hypothesis="qué programas consumen más material y a qué ritmo",
  decision="anticipar la reposición antes de una ola grande de matrículas (Elena)",
  delivery="batch", delivery_reason="El ritmo de consumo se lee en tendencias de días/semanas; carga horaria. La urgencia (quedarse sin stock) la cubre `stock_threshold_triggered` en stream.",
  props=inventory_core() + [
      P("order_id", POS_INT, desc="Id de la orden de salida (`inventory_asset_exits.id`)."),
      P("recipient_type", {"type": "string", "enum": ["client", "candidate", "consultant", "support_agent"]},
        desc="Tipo de destinatario. Sustituye al nombre: `assigned_to` (texto libre con nombres) NUNCA se emite."),
      P("exit_type", {"type": "string", "enum": ["allocation", "consumption"]}, desc="Asignación temporal (se devuelve) o consumo definitivo."),
      P("stock_after", NONNEG_INT, desc="Stock del producto tras aplicar la orden."),
  ],
  rules=currency_rule(),
  pii="Riesgo: la orden real guarda `assigned_to` (nombre de la persona). Sanitización: el emisor construye `properties` desde el allowlist y jamás copia `assigned_to`; el destinatario se reduce a `recipient_type`.",
  example={**INV_EX, "quantity": 3, "order_id": 877, "recipient_type": "candidate", "exit_type": "allocation", "stock_after": 6})

E(event_type="stock_threshold_triggered", category="inventario", classification="obligatorio", source="backoffice_web",
  trigger="El stock de un producto cruza hacia abajo su mínimo configurado (`stock_before > threshold` y `stock_after <= threshold`) por una orden de salida. La API lo detecta (`threshold_crossed: true` en la respuesta 201, con `stock_before`, `stock_after` y `threshold` = `min_stock` del producto) y el backoffice lo emite. Una sola vez por cruce: se rearma cuando una entrada deja el stock por encima del mínimo. `threshold_raised` queda reservado para cuando exista edición de `min_stock`.",
  where="`uis/backoffice/inventory/src/views/outbound.ts`, tras `outbound_order_created`, si la respuesta trae `threshold_crossed: true`.",
  hypothesis="con qué frecuencia un programa se queda sin material disponible",
  decision="ajustar el umbral mínimo o acelerar la reimpresión/reproducción de ese material",
  delivery="stream", delivery_reason="Un kit agotado bloquea la incorporación de una nueva contratación o la entrega de un certificado; reimprimir o reasignar lleva días, así que cada hora de retraso en saberlo cuenta.",
  props=inventory_core(quantity_desc="Unidades de la orden que provocó el cruce; si `trigger_reason=threshold_raised`, el stock actual (siempre ≥ 1 en ese caso).") + [
      P("trigger_reason", {"type": "string", "enum": ["outbound_order", "threshold_raised"]}, desc="Qué provocó el cruce."),
      P("trigger_order_id", nullable(POS_INT), desc="Id de la orden de salida que provocó el cruce; `null` si `trigger_reason=threshold_raised`."),
      P("stock_before", NONNEG_INT, desc="Stock antes del cruce."),
      P("stock_after", NONNEG_INT, desc="Stock después del cruce."),
      P("threshold", NONNEG_INT, desc="Mínimo configurado del producto (`min_stock`) en el momento del cruce."),
      P("is_depleted", {"type": "boolean"}, desc="`true` si `stock_after = 0` (agotado del todo)."),
  ],
  rules=currency_rule(),
  example={**INV_EX, "quantity": 3, "trigger_reason": "outbound_order", "trigger_order_id": 877, "stock_before": 7,
           "stock_after": 4, "threshold": 5, "is_depleted": False})

E(event_type="direct_stock_edit_rejected", category="inventario", classification="obligatorio", source="backoffice_web",
  trigger="Un usuario intenta fijar el stock fuera de una orden con la acción «Ajustar stock» de la lista de activos: `PATCH /inventory/products/{asset_id}` (o `PUT`) responde siempre 405 con `code: direct_stock_edit_rejected`, el contexto del producto y los campos intentados.",
  where="`uis/backoffice/inventory/src/views/products.ts` (diálogo «Ajustar stock»), al recibir el 405, con `track()`; el rechazo lo aplica `reject_direct_stock_edit` en `services/api/app/routes/inventory.py`.",
  hypothesis="si el personal intenta saltarse el control de trazabilidad del material",
  decision="reforzar la capacitación o los permisos en la oficina donde esto ocurre con más frecuencia (Patricia)",
  delivery="stream", delivery_reason="Una ráfaga de intentos indica a alguien intentando saltarse la trazabilidad ahora mismo (cuenta comprometida o integración mal hecha); seguridad debe poder cortarla mientras ocurre. Patricia consume además el agregado semanal por oficina.",
  props=inventory_core(quantity_desc="Valor de stock que se intentó fijar si era un entero; `null` si no era numérico.", nullable_target=True) + [
      P("target_resolved", {"type": "boolean"}, desc="`true` si el intento apuntaba a un producto existente (las claves de inventario vienen rellenas); `false` si no (vienen `null`)."),
      P("http_method", METHOD, desc="Método del intento."),
      P("route_template", ROUTE_TEMPLATE, desc="Plantilla de ruta, nunca la URL real (ej. `/inventory/products/{asset_id}`)."),
      P("attempted_fields", {"type": "array", "items": {"type": "string", "enum": ["current_stock", "stock", "quantity", "other"]},
                             "minItems": 1, "uniqueItems": True}, desc="Campos de stock presentes en el intento."),
      P("rejection_status", {"type": "integer", "enum": [403, 405, 422]}, desc="Código HTTP devuelto."),
      P("user_role", ROLE, desc="Rol de quien lo intentó (para decidir permisos)."),
  ],
  rules=currency_rule(nullable_office=True),
  example={**INV_EX, "quantity": 100, "target_resolved": True, "http_method": "PATCH",
           "route_template": "/inventory/products/{asset_id}", "attempted_fields": ["current_stock"],
           "rejection_status": 405, "user_role": "user"})

E(event_type="kit_cost_variance_detected", category="inventario", classification="obligatorio", source="backoffice_web",
  trigger="Al crear una orden de entrada, su `unit_cost_minor` difiere más de `threshold_pct` (10 %) de la mediana de las últimas 5 órdenes anteriores del mismo producto, proveedor y oficina (misma moneda). La API lo calcula y lo devuelve en `cost_variance` de la respuesta 201; sin histórico suficiente (menos de 3 órdenes) es `null` y no se emite.",
  where="`uis/backoffice/inventory/src/views/inbound.ts`, tras `inbound_order_created`, si `cost_variance` no es `null`.",
  hypothesis="cuándo un proveedor de material sube precios de forma anómala",
  decision="alertar a Elena y a Laura para renegociar o buscar un proveedor alternativo",
  delivery="stream", delivery_reason="La alerta debe llegar antes de que se confirmen más pedidos al precio nuevo; esperar al lote diario puede significar otra orden aceptada con sobrecoste.",
  props=inventory_core() + [
      P("order_id", POS_INT, desc="Id de la orden de entrada que disparó la alerta."),
      P("supplier_id", POS_INT, desc="Id del proveedor."),
      P("unit_cost_minor", MINOR, desc="Costo unitario de esta orden, en unidades menores."),
      P("baseline_unit_cost_minor", MINOR, desc="Mediana de las últimas 5 órdenes anteriores (mismo producto + proveedor + oficina/moneda)."),
      P("baseline_sample_size", {"type": "integer", "minimum": 3, "maximum": 5}, desc="Órdenes usadas para la mediana."),
      P("variance_pct", {"type": "number"}, desc="`(unit_cost - baseline) / baseline × 100`, con signo, 1 decimal."),
      P("threshold_pct", {"type": "number", "exclusiveMinimum": 0}, desc="Umbral aplicado (10 por defecto, configurable)."),
      P("direction", {"type": "string", "enum": ["increase", "decrease"]}, desc="Subida (renegociar) o bajada (posible error de captura)."),
  ],
  rules=currency_rule(),
  example={**INV_EX, "order_id": 302, "supplier_id": 4, "unit_cost_minor": 1450, "baseline_unit_cost_minor": 1250,
           "baseline_sample_size": 5, "variance_pct": 16.0, "threshold_pct": 10, "direction": "increase"})

# --- inventory: identified opportunities ----------------------------------------------
REJ_FIELDS_DESC = "Nombres de los campos inválidos (solo el nombre, nunca el valor enviado)."
E(event_type="inbound_order_rejected", category="inventario", classification="oportunidad", source="backoffice_web",
  trigger="`POST /inventory/orders/inbound` responde 404 (producto inexistente), 422 (oficina distinta a la del producto, proveedor inexistente o inactivo) o 422 de validación.",
  where="`uis/backoffice/inventory/src/views/inbound.ts`, en el `catch` del envío (`ApiError` con 400/404/422).",
  hypothesis="qué productos y qué campos acumulan más errores al registrar entradas",
  decision="corregir el formulario de entrada o los datos del catálogo que más fallan",
  delivery="batch", delivery_reason="Se analiza como tendencia para priorizar mejoras de formulario; nadie actúa en minutos. Carga diaria.",
  user="required",
  props=[
      P("office", nullable(OFFICE), desc="Oficina enviada en la orden si era válida; `null` si no."),
      P("product_id", nullable(POS_INT), desc="Producto solicitado si existía; `null` si no."),
      P("rejection_reason", {"type": "string", "enum": ["product_not_found", "office_mismatch", "supplier_unavailable", "validation_failed"]}, desc="Motivo del rechazo."),
      P("failed_fields", FIELDS, desc=REJ_FIELDS_DESC),
      P("http_status", {"type": "integer", "enum": [400, 404, 422]}, desc="Código devuelto."),
  ],
  example={"office": "miami", "product_id": 12, "rejection_reason": "office_mismatch", "failed_fields": ["office"], "http_status": 422})

E(event_type="outbound_order_rejected", category="inventario", classification="oportunidad", source="backoffice_web",
  trigger="`POST /inventory/orders/outbound` responde 400 (stock insuficiente), 404, 422 (oficina distinta) o 422 de validación (p. ej. falta destinatario en una asignación).",
  where="`uis/backoffice/inventory/src/views/outbound.ts`, en el `catch` del envío (`ApiError` con 400/404/422).",
  hypothesis="cuánta demanda real queda sin atender por falta de stock y qué validaciones frenan a los operadores",
  decision="subir el mínimo de los productos con demanda insatisfecha y simplificar las validaciones que más fallan",
  delivery="batch", delivery_reason="La alerta inmediata de falta de material ya es `stock_threshold_triggered`; aquí se mide demanda perdida, que se revisa por día. Carga horaria.",
  props=[
      P("office", nullable(OFFICE), desc="Oficina enviada si era válida."),
      P("product_id", nullable(POS_INT), desc="Producto solicitado si existía."),
      P("rejection_reason", {"type": "string", "enum": ["insufficient_stock", "product_not_found", "office_mismatch", "validation_failed"]}, desc="Motivo del rechazo."),
      P("failed_fields", FIELDS, desc=REJ_FIELDS_DESC),
      P("http_status", {"type": "integer", "enum": [400, 404, 422]}, desc="Código devuelto."),
      P("requested_quantity", nullable(POS_INT), desc="Cantidad pedida si era válida."),
      P("available_stock", nullable(NONNEG_INT), desc="Stock disponible en el momento (solo con `insufficient_stock`)."),
  ],
  example={"office": "valencia", "product_id": 12, "rejection_reason": "insufficient_stock", "failed_fields": [],
           "http_status": 400, "requested_quantity": 10, "available_stock": 4})

E(event_type="product_created", category="inventario", classification="oportunidad", source="api",
  trigger="`POST /inventory/products` responde 201.",
  where="`services/api/app/routes/inventory.py` → `create_product`, tras commit.",
  hypothesis="cómo crece el catálogo de material por programa, categoría y oficina",
  decision="detectar programas sin material propio y productos duplicados entre oficinas antes de que fragmenten el stock",
  delivery="batch", delivery_reason="Es un cambio de catálogo poco frecuente que se revisa mensualmente. Carga diaria.",
  props=[P("office", OFFICE), P("product_id", POS_INT), P("product_category", CATEGORY), P("programme_id", PROGRAMME),
         P("currency", CURRENCY), P("threshold", NONNEG_INT, desc="Mínimo (`min_stock`) con el que nace el producto.")],
  rules=currency_rule(),
  example={"office": "miami", "product_id": 31, "product_category": "onboarding_equipment",
           "programme_id": "onboarding-soporte", "currency": "USD", "threshold": 5})

E(event_type="product_create_rejected", category="inventario", classification="oportunidad", source="api",
  trigger="`POST /inventory/products` responde 409 (SKU duplicado) o 422 de validación (sin contar campos de stock, que son `direct_stock_edit_rejected`).",
  where="`services/api/app/routes/inventory.py` → `create_product` y handler de validación.",
  hypothesis="si los operadores dan de alta material que ya existe (SKU duplicado) o no entienden el formulario",
  decision="añadir búsqueda previa de SKU o reglas de nomenclatura por programa",
  delivery="batch", delivery_reason="Mejora de catálogo, sin urgencia operativa. Carga diaria.",
  props=[P("office", nullable(OFFICE), desc="Oficina enviada si era válida."),
         P("product_category", nullable(CATEGORY), desc="Categoría enviada si era válida."),
         P("rejection_reason", {"type": "string", "enum": ["duplicate_sku", "validation_failed"]}, desc="Motivo."),
         P("failed_fields", FIELDS, desc=REJ_FIELDS_DESC)],
  example={"office": "valencia", "product_category": "training_kit", "rejection_reason": "duplicate_sku", "failed_fields": ["sku"]})

# --- navigation / funnel --------------------------------------------------------------
E(event_type="order_form_started", category="navegacion", classification="oportunidad", source="backoffice_web",
  trigger="Primera interacción (primer `input` o `change`) en el formulario de entrada, salida o alta de producto, una vez por instancia del formulario.",
  where="`uis/backoffice/inventory/src/views/inbound.ts`, `outbound.ts`, `products.ts` (listener `input` con `{ once: true }`).",
  hypothesis="cuántas órdenes se empiezan frente a cuántas se terminan (denominador del embudo)",
  decision="priorizar el rediseño del formulario con peor tasa de finalización",
  delivery="batch", delivery_reason="El embudo se analiza por semana; carga diaria.",
  props=[P("form", FORM, desc="Formulario."), P("ui_language", LANG, desc="Idioma de la interfaz; independiente de la oficina.")],
  example={"form": "outbound_order", "ui_language": "es"})

E(event_type="order_form_abandoned", category="navegacion", classification="oportunidad", source="backoffice_web",
  trigger="Un formulario con `order_form_started` se abandona sin respuesta 201: cambio de ruta, cierre de pestaña (`pagehide` + `sendBeacon`) o sesión caducada.",
  where="Mismas vistas; limpieza al salir de la vista y listener `pagehide`.",
  hypothesis="en qué paso y por qué los operadores dejan las órdenes a medias",
  decision="simplificar o reordenar el campo donde más se abandona, o alargar la sesión si el motivo es la caducidad",
  delivery="batch", delivery_reason="Decisión de diseño de producto, semanal. Carga diaria.",
  props=[P("form", FORM, desc="Formulario."),
         P("last_field", FIELD_NAME, desc="Último campo tocado (nombre, nunca su valor)."),
         P("time_in_form_ms", NONNEG_INT, desc="Tiempo desde `order_form_started`."),
         P("had_validation_error", {"type": "boolean"}, desc="Si hubo algún `form_validation_failed` o rechazo de la API antes de abandonar."),
         P("exit_reason", {"type": "string", "enum": ["navigated_away", "page_closed", "session_expired"]}, desc="Cómo terminó.")],
  example={"form": "inbound_order", "last_field": "supplier", "time_in_form_ms": 48200, "had_validation_error": True, "exit_reason": "navigated_away"})

E(event_type="page_viewed", category="navegacion", classification="oportunidad", source="backoffice_web",
  trigger="El router de la SPA termina de renderizar una sección (y en las páginas estáticas: proveedores, incidencias, análisis), con debounce de 2 s para la misma sección.",
  where="`uis/backoffice/inventory/src/app.ts` (función `navigate`/render) y el `<script>` de cada página estática.",
  hypothesis="qué secciones usan realmente los operadores y en qué orden",
  decision="simplificar, mover al menú principal o retirar secciones según su uso real",
  delivery="batch", delivery_reason="Uso agregado por semana; carga diaria.",
  user="nullable",
  props=[P("route_section", SECTION, desc="Sección lógica. NUNCA la URL: `/reset-password?token=` lleva un secreto en la query."),
         P("previous_section", nullable(SECTION), desc="Sección anterior en la misma sesión."),
         P("ui_language", LANG, desc="Idioma de la interfaz; independiente de la oficina."),
         P("viewport_class", {"type": "string", "enum": ["mobile", "tablet", "desktop"]}, desc="Ancho de ventana en 3 tramos (no el user agent).")],
  pii="Riesgo: la URL de restablecimiento lleva un token. Sanitización: solo se emite `route_section` (enumeración); la URL, la query y el `referrer` no se envían.",
  example={"route_section": "order_history", "previous_section": "products", "ui_language": "es", "viewport_class": "desktop"})

# --- errors ---------------------------------------------------------------------------
E(event_type="form_validation_failed", category="errores", classification="oportunidad", source="backoffice_web",
  trigger="La validación del navegador bloquea un envío (antes de llamar a la API). Una vez por intento de envío, no por tecla ni por `blur`.",
  where="Manejadores `submit` de las vistas de `uis/backoffice/inventory/src/views/` y de `suppliers`/`incidents`.",
  hypothesis="qué campos frenan a los operadores antes de que la orden llegue a la API (los rechazos de servidor son `*_rejected`)",
  decision="mejorar etiquetas, valores por defecto o ayudas del campo que más falla",
  delivery="batch", delivery_reason="Mejora de UX, semanal. Carga diaria.",
  props=[P("form", {"type": "string", "enum": ["inbound_order", "outbound_order", "product_create", "login", "register",
                                                "change_password", "reset_password", "supplier_create", "incident_report"]}, desc="Formulario."),
         P("failed_fields", {**FIELDS, "minItems": 1}, desc=REJ_FIELDS_DESC),
         P("product_id", nullable(POS_INT), desc="Producto seleccionado, si el formulario es de inventario.")],
  user="nullable",
  example={"form": "outbound_order", "failed_fields": ["assigned_to"], "product_id": 12})

E(event_type="frontend_error_captured", category="errores", classification="oportunidad", source="backoffice_web",
  trigger="Error JavaScript no capturado (`window.onerror`) o promesa rechazada sin manejar (`unhandledrejection`).",
  where="Listener global registrado en `uis/backoffice/inventory/src/main.ts` y en las páginas estáticas.",
  hypothesis="qué errores rompen la interfaz en producción y desde qué versión",
  decision="priorizar el arreglo o revertir el despliegue que los introdujo",
  delivery="stream", delivery_reason="Un error nuevo tras un despliegue puede impedir registrar órdenes en toda una oficina; hay que verlo en minutos para revertir.",
  user="nullable",
  props=[P("error_name", {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$", "maxLength": 60}, desc="Clase del error (`TypeError`)."),
         P("message_fingerprint", {"type": "string", "pattern": "^[0-9a-f]{16}$"}, desc="FNV-1a de 64 bits (16 hex) del mensaje tras sustituir emails, números y texto entre comillas por marcadores. El mensaje no se envía. (No se usa SHA-256: `crypto.subtle` solo existe en contextos HTTPS y producción sirve HTTP.)"),
         P("source_file", {"type": "string", "pattern": "^[A-Za-z0-9._-]+\\.js$", "maxLength": 80}, desc="Nombre del fichero del bundle, sin ruta ni query."),
         P("line", NONNEG_INT, desc="Línea."), P("column", NONNEG_INT, desc="Columna."),
         P("route_section", SECTION, desc="Sección donde ocurrió."),
         P("suppressed_count", SUPPRESSED, desc="Repeticiones del mismo `message_fingerprint` omitidas por el throttle desde el último envío.")],
  pii="Riesgo: los mensajes y stacks pueden incluir datos tecleados (emails, nombres). Sanitización: solo se envía la huella del mensaje normalizado; nunca el mensaje, el stack ni variables.",
  example={"error_name": "TypeError", "message_fingerprint": "3fa2c41b9e07d6a5", "source_file": "outbound.js",
           "line": 88, "column": 14, "route_section": "outbound_order", "suppressed_count": 0})

E(event_type="view_chunk_load_failed", category="errores", classification="oportunidad", source="backoffice_web",
  trigger="Falla el `import()` de una vista diferida en `lazyView` (red caída o bundle viejo tras un despliegue).",
  where="`uis/backoffice/inventory/src/lazy.ts`, en el `catch` de `load()`.",
  hypothesis="si la carga diferida introducida en la tarea 04 deja a operadores sin poder abrir entradas, salidas o historial",
  decision="revertir el despliegue o precargar las vistas críticas",
  delivery="stream", delivery_reason="Tras un despliegue, un chunk que falta bloquea a todos los operadores en esa vista; detectarlo en minutos decide el rollback.",
  user="nullable",
  props=[P("view", {"type": "string", "enum": ["inbound_order", "outbound_order", "order_history", "profile", "change_password"]}, desc="Vista diferida."),
         P("failures_in_session", POS_INT, desc="Fallos de esa vista en la sesión (lazyView reintenta en la siguiente navegación)."),
         P("network_online", {"type": "boolean"}, desc="`navigator.onLine` al fallar, para separar cortes de red de bundles rotos.")],
  example={"view": "outbound_order", "failures_in_session": 1, "network_online": True})

E(event_type="api_request_failed", category="errores", classification="oportunidad", source="backoffice_web",
  trigger="Una llamada del cliente HTTP (`lib/http.ts`) termina en error de red, timeout o 5xx. Los 4xx son validaciones de negocio y tienen sus propios eventos.",
  where="`uis/backoffice/inventory/src/lib/http.ts`, en el manejo de respuesta/excepción.",
  hypothesis="qué parte del backend falla visto desde el operador, incluidos cortes que el servidor no registra",
  decision="abrir incidente o escalar el VPS cuando la tasa de fallos supera el umbral",
  delivery="stream", delivery_reason="Una racha de 5xx o errores de red es una caída en curso; operaciones necesita saberlo en minutos.",
  user="nullable",
  props=[P("route_template", ROUTE_TEMPLATE, desc="Plantilla de la ruta llamada."), P("http_method", METHOD, desc="Método."),
         P("http_status", {"type": "integer", "minimum": 0, "maximum": 599}, desc="Código; 0 si no hubo respuesta."),
         P("failure_kind", {"type": "string", "enum": ["network_error", "timeout", "server_error"]}, desc="Tipo de fallo."),
         P("duration_ms", NONNEG_INT, desc="Duración hasta el fallo."),
         P("suppressed_count", SUPPRESSED, desc="Repeticiones omitidas por el throttle.")],
  example={"route_template": "/inventory/orders/outbound", "http_method": "POST", "http_status": 502,
           "failure_kind": "server_error", "duration_ms": 30012, "suppressed_count": 2})

E(event_type="server_error_raised", category="errores", classification="oportunidad", source="api",
  trigger="Una excepción no controlada termina en 500.",
  where="Exception handler global en `services/api/app/main.py`.",
  hypothesis="qué rutas y tipos de excepción producen 500 en producción",
  decision="priorizar correcciones y decidir rollback",
  delivery="stream", delivery_reason="Un 500 en órdenes significa material que no se registra; hay que reaccionar en minutos.",
  user="nullable", session="nullable",
  props=[P("route_template", ROUTE_TEMPLATE, desc="Plantilla de ruta."), P("http_method", METHOD, desc="Método."),
         P("exception_type", {"type": "string", "pattern": "^[A-Za-z_][A-Za-z0-9_.]*$", "maxLength": 80}, desc="Clase de la excepción. Sin mensaje ni stack.")],
  pii="Riesgo: mensajes de excepción con valores de SQL o del cuerpo. Sanitización: solo la clase; el detalle va a los logs del servidor con el mismo `requestId`.",
  example={"route_template": "/inventory/orders/inbound", "http_method": "POST", "exception_type": "sqlalchemy.exc.OperationalError"})

# --- authentication -------------------------------------------------------------------
E(event_type="user_login_succeeded", category="autenticacion", classification="oportunidad", source="api",
  trigger="`POST /auth/login` devuelve 200 con token.",
  where="`services/api/app/routes/authentication.py` → `login`.",
  hypothesis="cuántos operadores usan el sistema cada día por rol",
  decision="dimensionar formación y licencias, y detectar cuentas que ya no se usan para desactivarlas",
  delivery="batch", delivery_reason="Adopción diaria/semanal. Carga diaria.",
  props=[P("user_role", ROLE, desc="Rol del usuario."),
         P("client", {"type": "string", "enum": ["backoffice_web", "api_client"]}, desc="`backoffice_web` si llega `X-Session-Id`; si no, `api_client`.")],
  pii="`userId` es el id interno de la cuenta (`user_uuid`), no un dato personal. El email del login nunca se emite.",
  example={"user_role": "manager", "client": "backoffice_web"})

E(event_type="user_login_failed", category="autenticacion", classification="oportunidad", source="api",
  trigger="`POST /auth/login` responde 401 (credenciales inválidas o cuenta inactiva) o 422.",
  where="`services/api/app/routes/authentication.py` → `login`.",
  hypothesis="si hay ataques de fuerza bruta o relleno de credenciales, o usuarios legítimos bloqueados",
  decision="activar límite de intentos o bloqueo temporal, o contactar a la oficina afectada",
  delivery="stream", delivery_reason="Un ataque de credenciales se frena mientras ocurre; un lote diario llega tarde.",
  user="null",
  props=[P("failure_reason", {"type": "string", "enum": ["invalid_credentials", "inactive_account", "validation_failed"]}, desc="Motivo interno (la respuesta al cliente no cambia)."),
         P("account_key", ACCOUNT_KEY, desc="HMAC-SHA256 del email normalizado con una clave aleatoria que la API genera en memoria cada 24 h (no es una variable de entorno; 16 hex). Permite contar intentos por cuenta en el día, no identificarla ni unir días."),
         P("client_ip_key", IP_KEY, desc="HMAC-SHA256 de la IP (IPv4 /24, IPv6 /48) con la misma clave diaria."),
         P("suppressed_count", SUPPRESSED, desc="Intentos del mismo par cuenta+IP omitidos por el throttle (1 evento cada 10 s).")],
  pii="Contiene datos personales seudonimizados: email e IP. Sanitización: nunca en claro; HMAC con clave diaria rotada y descartada a las 48 h. `userId` siempre `null` para no revelar si la cuenta existe.",
  example={"failure_reason": "invalid_credentials", "account_key": "ak_9c1e0b7f3a5d2e48", "client_ip_key": "ip_51b0e2c4d7a9f316", "suppressed_count": 0})

E(event_type="session_expired", category="autenticacion", classification="oportunidad", source="backoffice_web",
  trigger="Una petición autenticada recibe 401 y la app cierra la sesión (`onUnauthorized` en `app.ts`).",
  where="`uis/backoffice/inventory/src/app.ts` (handler AUTH02-10), antes de redirigir al login.",
  hypothesis="si la caducidad del token interrumpe a los operadores en mitad de una orden",
  decision="ajustar `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` o introducir refresh tokens",
  delivery="batch", delivery_reason="Se ajusta una configuración tras ver la tendencia semanal. Carga diaria.",
  props=[P("reason", {"type": "string", "enum": ["token_expired", "token_invalid"]}, desc="`token_expired` si el `exp` del JWT (leído sin verificar) ya pasó."),
         P("session_age_s", NONNEG_INT, desc="Segundos desde el login."),
         P("route_section", SECTION, desc="Sección donde caducó."),
         P("had_unsaved_form", {"type": "boolean"}, desc="Si había un formulario empezado sin enviar (trabajo perdido).")],
  example={"reason": "token_expired", "session_age_s": 3712, "route_section": "inbound_order", "had_unsaved_form": True})

E(event_type="session_ended", category="autenticacion", classification="oportunidad", source="backoffice_web",
  trigger="El usuario pulsa «Cerrar sesión» (`data-logout`).",
  where="`uis/backoffice/inventory/src/app.ts` → `onLogout`, antes de `session.logout()`.",
  hypothesis="cuánto dura una sesión de trabajo normal",
  decision="fijar una caducidad de token que no corte sesiones normales (junto con `session_expired`)",
  delivery="batch", delivery_reason="Dato de configuración, revisión mensual. Carga diaria.",
  props=[P("session_duration_s", NONNEG_INT, desc="Segundos desde el login."), P("route_section", SECTION, desc="Sección al salir.")],
  example={"session_duration_s": 5400, "route_section": "order_history"})

E(event_type="password_reset_requested", category="autenticacion", classification="oportunidad", source="api",
  trigger="`POST /auth/forgot-password` responde 202/200 (aceptada) o 429 (límite).",
  where="`services/api/app/routes/password.py` → `forgot_password`.",
  hypothesis="cuántos usuarios olvidan la contraseña y si alguien abusa del endpoint",
  decision="mejorar el onboarding de contraseñas o endurecer el límite de peticiones",
  delivery="batch", delivery_reason="Tendencia semanal; el abuso masivo ya se ve en `user_login_failed` (stream). Carga diaria.",
  user="null",
  props=[P("outcome", {"type": "string", "enum": ["accepted", "rate_limited"]}, desc="Resultado. Nunca si el email existe."),
         P("client_ip_key", IP_KEY, desc="IP seudonimizada (clave diaria).")],
  pii="Respeta la protección anti-enumeración: ni email ni «la cuenta existe». IP solo seudonimizada.",
  example={"outcome": "accepted", "client_ip_key": "ip_51b0e2c4d7a9f316"})

E(event_type="password_reset_attempted", category="autenticacion", classification="oportunidad", source="api",
  trigger="`POST /auth/reset-password` termina (200, 400 por token inválido/caducado, 422).",
  where="`services/api/app/routes/password.py` → `reset_password`.",
  hypothesis="si los enlaces de restablecimiento caducan antes de que el usuario los use",
  decision="ajustar la vida del token de restablecimiento o el texto del email",
  delivery="batch", delivery_reason="Ajuste de configuración, semanal. Carga diaria.",
  user="nullable",
  props=[P("outcome", {"type": "string", "enum": ["succeeded", "invalid_or_expired_token", "validation_failed"]}, desc="Resultado.")],
  pii="El token nunca se emite. `userId` solo si `succeeded`.",
  example={"outcome": "invalid_or_expired_token"})

E(event_type="password_change_attempted", category="autenticacion", classification="oportunidad", source="api",
  trigger="`POST /auth/change-password` termina (200, 400, 401, 422).",
  where="`services/api/app/routes/password.py` → `change_password`.",
  hypothesis="si los usuarios cambian la contraseña y cuántas veces fallan la actual",
  decision="exigir o no una política de rotación y añadir ayuda en el formulario si los fallos son frecuentes",
  delivery="batch", delivery_reason="Higiene de seguridad, mensual. Carga diaria.",
  props=[P("outcome", {"type": "string", "enum": ["succeeded", "wrong_current_password", "same_as_current", "validation_failed"]}, desc="Resultado.")],
  pii="Ninguna contraseña ni longitud de contraseña se emite.",
  example={"outcome": "succeeded"})

E(event_type="user_registered", category="autenticacion", classification="oportunidad", source="api",
  trigger="`POST /users` responde 201.",
  where="`services/api/app/routes/users.py` → `create_user`.",
  hypothesis="a qué ritmo se incorporan cuentas nuevas y con qué rol",
  decision="planificar la formación de nuevos operadores y revisar altas con rol elevado",
  delivery="batch", delivery_reason="Revisión semanal. Carga diaria.",
  props=[P("user_role", ROLE, desc="Rol asignado.")],
  pii="Ni nombre ni email; `userId` = id interno de la cuenta creada.",
  example={"user_role": "user"})

E(event_type="resource_access_denied", category="autenticacion", classification="oportunidad", source="api",
  trigger="La API responde 403 (acceso a otro usuario, cambio de rol o privilegios sin ser admin, rol insuficiente).",
  where="`services/api/app/routes/users.py` (403 propios) y `require_roles` en `services/api/app/auth.py`.",
  hypothesis="si alguien intenta escalar privilegios o acceder a datos de otros",
  decision="revisar permisos o bloquear la cuenta si el patrón es sospechoso",
  delivery="stream", delivery_reason="Un intento de escalada es un incidente de seguridad en curso; hay que verlo en minutos.",
  props=[P("route_template", ROUTE_TEMPLATE, desc="Plantilla de ruta."), P("http_method", METHOD, desc="Método."),
         P("user_role", ROLE, desc="Rol de quien lo intentó."),
         P("denial_reason", {"type": "string", "enum": ["other_user_resource", "role_change_not_allowed", "privilege_change_not_allowed", "role_required"]}, desc="Motivo.")],
  example={"route_template": "/users/{user_id}", "http_method": "PUT", "user_role": "user", "denial_reason": "role_change_not_allowed"})

# --- suppliers / incidents (business beyond inventory) --------------------------------
E(event_type="supplier_rate_changed", category="proveedores", classification="oportunidad", source="api",
  trigger="`PATCH /suppliers/{supplier_id}/rate` responde 200.",
  where="`services/api/app/routes/suppliers.py` → `update_rate`.",
  hypothesis="qué proveedores de servicios suben su tarifa mensual y cuánto",
  decision="preparar la renegociación anual con datos (complementa `kit_cost_variance_detected`)",
  delivery="batch", delivery_reason="Las tarifas mensuales se negocian por contrato; revisión mensual. Carga diaria.",
  props=[P("supplier_id", POS_INT, desc="Id del proveedor."),
         P("supplier_category", {"type": "string", "enum": ["job_boards", "ats_software", "assessment_tools", "training_platforms",
                                                            "payroll_and_hr_software", "video_interview", "background_check",
                                                            "office_and_facilities", "it_and_software_licenses"]}, desc="Categoría del proveedor."),
         P("currency", CURRENCY, desc="Moneda del contrato del proveedor."),
         P("previous_rate_minor", MINOR, desc="Tarifa anterior en unidades menores."),
         P("new_rate_minor", MINOR, desc="Tarifa nueva en unidades menores."),
         P("change_pct", {"type": "number"}, desc="Variación porcentual con signo.")],
  pii="Excluye `name`, `contact_email` y `notes` del proveedor (contacto personal y texto libre).",
  example={"supplier_id": 4, "supplier_category": "training_platforms", "currency": "EUR", "previous_rate_minor": 120000,
           "new_rate_minor": 132000, "change_pct": 10.0})

E(event_type="supplier_status_changed", category="proveedores", classification="oportunidad", source="api",
  trigger="`PATCH /suppliers/{supplier_id}/status` responde 200.",
  where="`services/api/app/routes/suppliers.py` → `update_status`.",
  hypothesis="cuántos proveedores se suspenden y en qué categorías",
  decision="buscar alternativas en categorías con suspensiones repetidas",
  delivery="batch", delivery_reason="Decisión de compras, mensual. Carga diaria.",
  props=[P("supplier_id", POS_INT, desc="Id del proveedor."),
         P("previous_status", {"type": "string", "enum": ["active", "suspended"]}, desc="Estado anterior."),
         P("new_status", {"type": "string", "enum": ["active", "suspended"]}, desc="Estado nuevo.")],
  example={"supplier_id": 7, "previous_status": "active", "new_status": "suspended"})

INC_CATS = ["technical_failure", "process_error", "client_complaint", "candidate_issue", "staff_issue", "sla_breach", "data_quality", "other"]
BRANCH = {"type": "string", "enum": ["central", "valencia_operations", "miami_office", "remote"]}
E(event_type="incident_reported", category="incidencias", classification="oportunidad", source="api",
  trigger="`POST /incidents` responde 201.",
  where="`services/api/app/incidents/router.py` → `create_incident`, tras commit (junto a `_invalidate_incident_reads`).",
  hypothesis="qué tipo de incidencias crecen y en qué sede",
  decision="asignar refuerzos o revisar el proceso en la sede con más incidencias de una categoría",
  delivery="batch", delivery_reason="El panel de incidencias ya muestra el día; la telemetría alimenta tendencias. Carga horaria.",
  props=[P("incident_id", POS_INT, desc="Id de la incidencia."),
         P("incident_category", {"type": "string", "enum": INC_CATS}, desc="Categoría."),
         P("origin", {"type": "string", "enum": ["customer", "branch", "internal"]}, desc="Origen."),
         P("branch", BRANCH, desc="Sede.")],
  pii="Excluye `title` y `description` (texto libre que puede nombrar a candidatos o clientes).",
  example={"incident_id": 55, "incident_category": "sla_breach", "origin": "customer", "branch": "miami_office"})

E(event_type="incident_status_changed", category="incidencias", classification="oportunidad", source="api",
  trigger="`PATCH /incidents/{incident_id}/status` responde 200.",
  where="`services/api/app/incidents/router.py` → `update_status`, tras commit.",
  hypothesis="cuánto tarda cada sede en resolver cada tipo de incidencia",
  decision="fijar objetivos de resolución por categoría y detectar cuellos de botella",
  delivery="batch", delivery_reason="Métrica de gestión semanal. Carga diaria.",
  props=[P("incident_id", POS_INT, desc="Id."),
         P("incident_category", {"type": "string", "enum": INC_CATS}, desc="Categoría."),
         P("branch", BRANCH, desc="Sede."),
         P("previous_status", {"type": "string", "enum": ["open", "in_progress", "resolved", "discarded"]}, desc="Estado anterior."),
         P("new_status", {"type": "string", "enum": ["open", "in_progress", "resolved", "discarded"]}, desc="Estado nuevo."),
         P("time_open_s", NONNEG_INT, desc="Segundos desde la creación.")],
  example={"incident_id": 55, "incident_category": "sla_breach", "branch": "miami_office", "previous_status": "in_progress",
           "new_status": "resolved", "time_open_s": 86400})

E(event_type="incident_analysis_completed", category="incidencias", classification="oportunidad", source="api",
  trigger="`POST /incidents/analyze` (analizador CSV) termina con 200 o 400.",
  where="`services/api/app/api/routes/incidents.py` → `analyze_incidents`.",
  hypothesis="si el analizador CSV se usa y qué proporción de archivos llega mal formada",
  decision="mantener, mejorar la plantilla CSV o retirar la herramienta",
  delivery="batch", delivery_reason="Uso de herramienta, mensual. Carga diaria.",
  props=[P("outcome", {"type": "string", "enum": ["succeeded", "rejected"]}, desc="Resultado."),
         P("file_size_kb", NONNEG_INT, desc="Tamaño del archivo."),
         P("rows_total", nullable(NONNEG_INT), desc="Filas leídas, si se pudo parsear."),
         P("duration_ms", NONNEG_INT, desc="Duración del análisis.")],
  pii="Ni el nombre del archivo ni su contenido (incidencias con texto libre).",
  example={"outcome": "succeeded", "file_size_kb": 84, "rows_total": 1200, "duration_ms": 640})

# --- performance ----------------------------------------------------------------------
E(event_type="api_latency_recorded", category="rendimiento", classification="oportunidad", source="api",
  trigger="Cada 60 s, por cada combinación ruta+método+clase de estado con tráfico, el middleware `timing_middleware` vuelca el agregado de la ventana (nunca un evento por petición).",
  where="`services/api/app/main.py` → `timing_middleware` (ya mide la duración) + agregador en memoria.",
  hypothesis="qué endpoints se degradan y cuándo, en un VPS de 957 MB compartido con otro servicio",
  decision="optimizar, cachear (como en la tarea 04) o ampliar el VPS",
  delivery="stream", delivery_reason="Una latencia sostenida alta en órdenes frena a los operadores ahora; la alerta (p95 > 1000 ms durante 5 ventanas) tiene que llegar en minutos.",
  user="null", session="null",
  props=[P("route_template", ROUTE_TEMPLATE, desc="Plantilla de ruta."), P("http_method", METHOD, desc="Método."),
         P("status_class", {"type": "string", "enum": ["2xx", "3xx", "4xx", "5xx"]}, desc="Clase de estado."),
         P("window_start", {"type": "string", "format": "date-time"}, desc="Inicio de la ventana (UTC, ISO 8601)."),
         P("window_seconds", {"type": "integer", "const": 60}, desc="Duración de la ventana."),
         P("request_count", POS_INT, desc="Peticiones en la ventana."),
         P("p50_ms", {"type": "number", "minimum": 0}, desc="Mediana."), P("p95_ms", {"type": "number", "minimum": 0}, desc="Percentil 95."),
         P("max_ms", {"type": "number", "minimum": 0}, desc="Máximo.")],
  pii="Agregado: sin usuario ni sesión. `requestId` identifica el volcado, no una petición.",
  example={"route_template": "/inventory/products", "http_method": "GET", "status_class": "2xx", "window_start": "2026-12-12T10:15:00Z",
           "window_seconds": 60, "request_count": 42, "p50_ms": 18.4, "p95_ms": 61.0, "max_ms": 130.2})

E(event_type="page_load_measured", category="rendimiento", classification="oportunidad", source="backoffice_web",
  trigger="Al completar la carga inicial de una página del backoffice (`load` + Navigation Timing / Resource Timing).",
  where="`uis/backoffice/inventory/src/main.ts` y las páginas estáticas.",
  hypothesis="cuánto tarda en abrirse el backoffice en cada sección y si la carga diferida sigue reduciendo el JavaScript inicial",
  decision="fijar un presupuesto de rendimiento (p75 `load_ms` < 2500) y frenar cambios que lo rompan",
  delivery="batch", delivery_reason="Presupuesto que se revisa por versión; carga diaria.",
  user="nullable",
  props=[P("route_section", SECTION, desc="Sección inicial."),
         P("ttfb_ms", NONNEG_INT, desc="Tiempo hasta el primer byte."),
         P("dom_content_loaded_ms", NONNEG_INT, desc="DOMContentLoaded."), P("load_ms", NONNEG_INT, desc="Evento load."),
         P("js_request_count", NONNEG_INT, desc="Recursos JS solicitados."),
         P("js_transfer_kb", NONNEG_INT, desc="KiB de JS transferidos."),
         P("navigation_type", {"type": "string", "enum": ["navigate", "reload", "back_forward"]}, desc="Tipo de navegación.")],
  example={"route_section": "login", "ttfb_ms": 85, "dom_content_loaded_ms": 410, "load_ms": 690, "js_request_count": 19,
           "js_transfer_kb": 72, "navigation_type": "navigate"})

E(event_type="cache_stats_recorded", category="rendimiento", classification="oportunidad", source="api",
  trigger="Cada 5 min, por cada caché registrada en `app/cache.py` (`REGISTRY`), se vuelcan aciertos, fallos e invalidaciones de la ventana.",
  where="`services/api/app/cache.py` (contadores en `TTLCache`) + volcado periódico.",
  hypothesis="si el TTL de 30 s de las cachés de incidencias (tarea 04) acierta lo suficiente para justificarse",
  decision="ajustar el TTL o retirar una caché que no aporta",
  delivery="batch", delivery_reason="Ajuste de configuración, mensual. Carga diaria.",
  user="null", session="null",
  props=[P("cache_name", {"type": "string", "enum": ["incident_list", "incident_summary"]}, desc="Caché."),
         P("window_seconds", {"type": "integer", "const": 300}, desc="Ventana."),
         P("hits", NONNEG_INT, desc="Aciertos."), P("misses", NONNEG_INT, desc="Fallos."),
         P("invalidations", NONNEG_INT, desc="Invalidaciones por escrituras.")],
  example={"cache_name": "incident_summary", "window_seconds": 300, "hits": 140, "misses": 12, "invalidations": 3})


# ---------------------------------------------------------------- JSON Schema build
SOURCES = ["api", "backoffice_web", "job"]


def envelope_defs():
    return {
        "eventId": {"type": "string", "pattern": UUID_RE, "description": "UUID v4 único del evento (deduplicación)."},
        "timestamp": {"type": "string", "format": "date-time",
                      "pattern": "^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(\\.\\d{1,6})?Z$",
                      "description": "Momento en que ocurrió el hecho, ISO 8601 en UTC con sufijo Z."},
        "sessionId": {"type": ["string", "null"], "pattern": UUID_RE,
                      "description": "UUID v4 de la sesión de trabajo: lo genera el TelemetryService al iniciar sesión (y uno anónimo antes del login) y lo guarda en sessionStorage. null solo en eventos agregados o sin navegador."},
        "userId": {"type": ["string", "null"], "pattern": UUID_RE,
                   "description": "Id interno (user_uuid, UUID v4) del usuario autenticado, tomado de GET /auth/me. Nunca email, nombre ni contraseña. null si no hay sesión iniciada."},
        "event_type": {"type": "string", "pattern": "^[a-z]+(_[a-z]+)+$", "description": "Taxonomía entidad_acción en snake_case."},
        "schemaVersion": {"type": "string", "pattern": "^\\d+\\.\\d+\\.\\d+$", "description": "SemVer del esquema del evento."},
        "requestId": {"type": "string", "pattern": UUID_RE, "description": "UUID v4 de correlación. Hoy lo genera el TelemetryService por evento; la fase de almacenamiento lo unirá a la cabecera X-Request-Id de la API."},
        "source": {"type": "string", "enum": SOURCES, "description": "Emisor."},
        "environment": {"type": "string", "enum": ["production", "staging", "development", "test"], "description": "Entorno."},
        "appVersion": {"type": "string", "pattern": "^[0-9A-Za-z._-]{1,40}$", "description": "Versión desplegada (SHA corto de git)."},
    }


ENVELOPE_KEYS = list(envelope_defs().keys()) + ["properties"]


def build_event_schema(ev):
    props_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": [p["name"] for p in ev["props"] if p["required"]],
        "properties": {p["name"]: {**p["schema"], "description": p["desc"]} for p in ev["props"]},
    }
    if ev["rules"]:
        props_schema["allOf"] = ev["rules"]
    ref = lambda k: {"$ref": f"#/definitions/envelope/{k}"}
    user = {"required": {"allOf": [ref("userId"), {"type": "string"}]}, "null": {"type": "null"}, "nullable": ref("userId")}[ev["user"]]
    session = {"required": {"allOf": [ref("sessionId"), {"type": "string"}]}, "null": {"type": "null"}, "nullable": ref("sessionId")}[ev["session"]]
    schema = {
        "title": ev["event_type"],
        "description": ev["trigger"],
        "type": "object",
        "additionalProperties": False,
        "required": ENVELOPE_KEYS,
        "properties": {
            "eventId": ref("eventId"), "timestamp": ref("timestamp"), "sessionId": session, "userId": user,
            "event_type": {"const": ev["event_type"]}, "schemaVersion": {"const": SCHEMA_VERSION},
            "requestId": ref("requestId"), "source": {"const": ev["source"]},
            "environment": ref("environment"), "appVersion": ref("appVersion"),
            "properties": props_schema,
        },
        "x-classification": ev["classification"],
        "x-category": ev["category"],
        "x-delivery": ev["delivery"],
        "x-delivery-reason": ev["delivery_reason"],
        "x-hypothesis": ev["hypothesis"],
        "x-decision": ev["decision"],
        "x-instrumentation-point": ev["where"],
        "x-pii": ev["pii"],
        "x-allowlist": [p["name"] for p in ev["props"]],
        "examples": [example_event(ev)],
    }
    return schema


def example_event(ev):
    ns = uuid.UUID("6f1c2a52-9a43-4d0e-8f2b-3c7d5e9a1b20")
    def u4(seed):
        h = uuid.uuid5(ns, seed).hex
        return f"{h[:8]}-{h[8:12]}-4{h[13:16]}-a{h[17:20]}-{h[20:32]}"
    user = None if ev["user"] == "null" else u4("operator-demo")
    session = None if ev["session"] == "null" else u4("session-demo")
    return {
        "eventId": u4("event-" + ev["event_type"]),
        "timestamp": "2026-12-12T10:15:30.123Z",
        "sessionId": session,
        "userId": user,
        "event_type": ev["event_type"],
        "schemaVersion": SCHEMA_VERSION,
        "requestId": u4("request-" + ev["event_type"]),
        "source": ev["source"],
        "environment": "production",
        "appVersion": "6932e7f",
        "properties": ev["example"],
    }


def build_document():
    events = {ev["event_type"]: build_event_schema(ev) for ev in EVENTS}
    return {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$id": "urn:nexova:telemetry:event-schemas:1.0.0",
        "title": "Nexova — esquemas de eventos de telemetría",
        "description": "Un evento válido cumple exactamente uno de los esquemas de definitions.events (oneOf). Cada esquema fija el envelope común y un allowlist cerrado de properties (additionalProperties: false). Las claves x-* son metadatos del plan (JSON Schema draft-07 las ignora al validar). Ver docs/telemetry/telemetry-plan.md.",
        "x-schema-version": SCHEMA_VERSION,
        "x-envelope-fields": ENVELOPE_KEYS,
        "definitions": {
            "envelope": envelope_defs(),
            "events": events,
        },
        "oneOf": [{"$ref": f"#/definitions/events/{name}"} for name in events],
    }


# ---------------------------------------------------------------- Markdown
CAT_LABEL = {"inventario": "Negocio · inventario", "proveedores": "Negocio · proveedores", "incidencias": "Negocio · incidencias",
             "autenticacion": "Autenticación y seguridad", "rendimiento": "Rendimiento", "errores": "Errores", "navegacion": "Navegación"}
USER_LABEL = {"required": "obligatorio (id interno)", "null": "siempre `null`", "nullable": "id interno o `null` si no hay sesión iniciada"}
SESSION_LABEL = {"required": "obligatorio", "null": "siempre `null` (agregado)", "nullable": "UUID si la petición trae `X-Session-Id`; si no, `null`"}


def type_str(s):
    t = s.get("type")
    if isinstance(t, list):
        base = [x for x in t if x != "null"]
        t_out = "/".join(base) + " \\| null"
    else:
        t_out = t or ""
    if "const" in s:
        return f"{t_out} = `{s['const']}`"
    if "enum" in s:
        vals = [v for v in s["enum"] if v is not None]
        return f"{t_out} ∈ {{{', '.join('`%s`' % v for v in vals)}}}"
    extras = []
    if "pattern" in s:
        extras.append(f"patrón `{s['pattern']}`")
    if "minimum" in s:
        extras.append(f"≥ {s['minimum']}")
    if "maximum" in s:
        extras.append(f"≤ {s['maximum']}")
    if t == "array" or (isinstance(t, str) and t == "array"):
        items = s["items"]
        inner = type_str(items)
        return f"array de {inner}" + (f", mín. {s['minItems']}" if "minItems" in s else "")
    return t_out + (f" ({', '.join(extras)})" if extras else "")


def catalog_table():
    rows = ["| # | `event_type` | Clasificación | Categoría | Fuente | Entrega | Frase de justificación |",
            "|---|---|---|---|---|---|---|"]
    for i, ev in enumerate(EVENTS, 1):
        cls = "**obligatorio**" if ev["classification"] == "obligatorio" else "oportunidad identificada"
        rows.append(f"| {i} | `{ev['event_type']}` | {cls} | {CAT_LABEL[ev['category']]} | `{ev['source']}` | {ev['delivery']} | "
                    f"Capturamos `{ev['event_type']}` porque necesitamos saber {ev['hypothesis']}, lo que nos permite tomar la decisión de {ev['decision']}. |")
    return "\n".join(rows)


def sheets():
    out = []
    for i, ev in enumerate(EVENTS, 1):
        cls = "obligatorio (BRIEFING)" if ev["classification"] == "obligatorio" else "oportunidad identificada"
        out.append(f"### {i}. `{ev['event_type']}`\n")
        out.append(f"- **Clasificación:** {cls} · **Categoría:** {CAT_LABEL[ev['category']]} · **Fuente:** `{ev['source']}`")
        out.append(f"- **Se dispara cuando:** {ev['trigger']}")
        out.append(f"- **Punto de instrumentación:** {ev['where']}")
        out.append(f"- **Frase:** Capturamos `{ev['event_type']}` porque necesitamos saber {ev['hypothesis']}, lo que nos permite tomar la decisión de {ev['decision']}.")
        out.append(f"- **Entrega:** **{ev['delivery']}** — {ev['delivery_reason']}")
        out.append(f"- **`userId`:** {USER_LABEL[ev['user']]} · **`sessionId`:** {SESSION_LABEL[ev['session']]}")
        out.append(f"- **PII / datos sensibles:** {ev['pii']}")
        out.append(f"- **Allowlist de `properties`:** " + ", ".join(f"`{p['name']}`" for p in ev["props"]))
        if ev["rules"]:
            out.append("- **Regla de coherencia:** `currency` = `EUR` si `office=valencia`, `USD` si `office=miami`"
                       + (", `null` si `office` es `null`." if len(ev["rules"]) == 3 else "."))
        out.append("")
        out.append("| Propiedad | Tipo | Obligatoria | Descripción |")
        out.append("|---|---|---|---|")
        for p in ev["props"]:
            out.append(f"| `{p['name']}` | {type_str(p['schema'])} | {'sí' if p['required'] else 'no'} | {p['desc']} |")
        out.append("")
    return "\n".join(out)


def main():
    here = Path(__file__).resolve().parent
    repo = here.parents[1]
    template = (here / "telemetry-plan.template.md").read_text(encoding="utf-8")
    doc = build_document()
    (repo / "docs/telemetry").mkdir(parents=True, exist_ok=True)
    schema_text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    (repo / "docs/telemetry/event-schemas.json").write_text(schema_text, encoding="utf-8")
    # Copy shipped with the API image (services/ is the Docker build context); tests keep both identical.
    (repo / "services/api/app/telemetry/event-schemas.json").write_text(schema_text, encoding="utf-8")
    counts = {"total": len(EVENTS), "obligatorio": sum(e["classification"] == "obligatorio" for e in EVENTS)}
    md = (template.replace("<!-- GENERATED:CATALOG -->", catalog_table())
                  .replace("<!-- GENERATED:SHEETS -->", sheets())
                  .replace("{{TOTAL}}", str(counts["total"]))
                  .replace("{{MANDATORY}}", str(counts["obligatorio"]))
                  .replace("{{IDENTIFIED}}", str(counts["total"] - counts["obligatorio"])))
    (repo / "docs/telemetry/telemetry-plan.md").write_text(md, encoding="utf-8")
    cats = sorted({e["category"] for e in EVENTS})
    print(counts, cats, {d: sum(e["delivery"] == d for e in EVENTS) for d in ("stream", "batch")})


if __name__ == "__main__":
    main()
