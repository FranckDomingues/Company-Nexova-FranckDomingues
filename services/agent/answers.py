"""Turns the incident tool result into Spanish text without a model: the status shown is the one the Incident
Manager returned, and when the tool could not answer the text says so — it never guesses a status."""

from __future__ import annotations

from typing import Any

STATUS = {"open": "abierta", "in_progress": "en curso", "resolved": "resuelta", "discarded": "descartada"}
CATEGORY = {"technical_failure": "fallo técnico", "process_error": "error de proceso", "client_complaint": "queja de cliente",
            "candidate_issue": "incidencia con candidato", "staff_issue": "incidencia de personal", "sla_breach": "incumplimiento de SLA",
            "data_quality": "calidad de datos", "other": "otra"}
ORIGIN = {"customer": "cliente", "branch": "sede", "internal": "interna"}
BRANCH = {"central": "Central", "valencia_operations": "Operaciones Valencia", "miami_office": "Oficina de Miami", "remote": "Remoto"}
SOURCE = "Fuente: gestor de incidencias"


def _date(value: str | None) -> str:
    return (value or "")[:10]


def _filters_text(query: dict[str, Any]) -> str:
    parts = []
    if query.get("status"):
        parts.append(f"en estado «{STATUS[query['status']]}»")
    if query.get("category"):
        parts.append(f"de tipo «{CATEGORY[query['category']]}»")
    if query.get("origin"):
        parts.append(f"de origen «{ORIGIN[query['origin']]}»")
    if query.get("branch"):
        parts.append(f"de {BRANCH[query['branch']]}")
    return " ".join(parts)


def describe_incidents(query: dict[str, Any], result: dict[str, Any]) -> str:
    ticket = f"la incidencia #{query['incident_id']}" if query.get("incident_id") else "las incidencias"
    if result["status"] == "unavailable":
        return (f"No pude confirmar el estado de {ticket} ahora mismo: el gestor de incidencias no respondió a tiempo. "
                "Vuelve a intentarlo en unos minutos; no te doy un estado sin confirmarlo.")
    if result["status"] == "not_found":
        return (f"No encuentro {ticket} en el gestor de incidencias. Revisa el número: no puedo confirmar un estado "
                "de un ticket que no existe.")
    incidents = result["incidents"]
    if query.get("incident_id"):
        i = incidents[0]
        updated = f"; última actualización el {_date(i.get('updated_at'))}" if i.get("updated_at") else ""
        return (f"La incidencia #{i['id']} «{i['title']}» está {STATUS[i['status']]} "
                f"({CATEGORY[i['category']]}, origen {ORIGIN[i['origin']]}, {BRANCH[i['branch']]}). "
                f"Se registró el {_date(i['created_at'])}{updated}.\n{SOURCE} (#{i['id']})")
    filters = _filters_text(query)
    total = result["total_matches"]
    if total == 0:
        return f"No hay incidencias {filters} en el gestor de incidencias.\n{SOURCE}".replace("  ", " ")
    noun = "incidencia" if total == 1 else "incidencias"
    lines = [f"Hay {total} {noun} {filters}".rstrip() + "." + (f" Las {len(incidents)} más recientes:" if total > len(incidents) else "")]
    lines += [f"- #{i['id']} «{i['title']}» — {STATUS[i['status']]}, {BRANCH[i['branch']]}, {_date(i['created_at'])}" for i in incidents]
    lines.append(SOURCE)
    return "\n".join(lines)
