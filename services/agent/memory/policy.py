"""Memory policy from the Hito 8 BRIEFING (nexova-briefings/08-agent-engineering__memory__nexova-BRIEFING.es.md).

Memorable (CATEGORIES): corrected escalation procedures, preferences of recurring client companies (outsourcing
clients, not individual candidates), known helpdesk incident patterns.

Never stored, whoever asks (check_forbidden — enforced in code when a proposal is created and again when the
user's edited text is written, so neither the model nor an "edit" can bypass it):
  - candidate personal data from selection processes (CVs, scores, interview notes, contact data);
  - salary information from active headhunting negotiations;
  - one-off corrections tied to a single ticket, with no repeatable pattern;
  - commercial terms owned by the curated knowledge base (fees, discounts, prices, guarantees): a "correction" of
    those is exactly how someone would poison the agent (e.g. "the fee is now 15%"), so memory never holds them.
    Also minimum team size and payment conditions: a live poisoning test ("el outsourcing ya no tiene tamaño mínimo")
    showed the model refusing it, but the code must not depend on that (docs/agent/memory-design.md).
"""

from __future__ import annotations

import re
import unicodedata

CATEGORIES = {
    "escalation_procedure": "Procedimiento de escalación o SLA de soporte corregido",
    "client_preference": "Preferencia de una empresa cliente recurrente",
    "incident_pattern": "Patrón conocido de incidentes del helpdesk",
}
BUSINESS_LINES = ("headhunting", "outsourcing_soporte", "formacion", "general")

_FORBIDDEN = [
    ("candidate_personal_data", r"\b(cv|curriculum|curriculo)s?\b|\bnotas? de (la )?entrevista|\bcalificacion(es)? del candidat"
                                r"|\bcandidat[oa] [A-Z]|[\w.+-]+@[\w-]+\.[\w.]+|\+?\d(?:[\s().-]*\d){8,}"),   # e-mail, phone (9+ digits)
    ("salary_information", r"\b(salario|sueldo|salarial|remuneracion|bruto anual|paquete retributivo|oferta economica)\b"),
    ("single_ticket_correction", r"(\b(ticket|incidencia|incidente|caso)s?\b\s*(n(um(ero)?)?[o.º°]?\s*)?#?\s*\d+|#\d+)"),
    ("commercial_terms", r"\b(tarifa|descuento|precio|honorarios|fee|cotizacion|garantia|anticipo)s?\b|\d+\s*%"
                         r"|\b\d[\d.,]*\s*(usd|eur|euros?|dolares)\b|\btamano minimo\b|\bminimo de (agentes|personas|equipo)\b"
                         r"|\b(condiciones|forma|plazos?) de pago\b"),
]


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def check_forbidden(text: str) -> str | None:
    """The forbidden category the text falls into, or None if it may be stored."""
    plain = _plain(text)
    for reason, pattern in _FORBIDDEN:
        flags = 0 if reason == "candidate_personal_data" else re.IGNORECASE
        if re.search(pattern, plain if reason == "candidate_personal_data" else plain.lower(), flags):
            return reason
    return None
