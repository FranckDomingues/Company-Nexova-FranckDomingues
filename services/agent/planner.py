"""Source planning (task 22): which sources a question needs — the incident tool, the RAG, or both — decided
from the question itself, without the user naming a source.

Deterministic on purpose: the decision is visible in the trace, testable, and costs no model call. The question is
split into clauses (sentences, and "… y qué/cuánto/dime …" joins); a clause about a ticket goes to the incident tool, every other
clause goes to the RAG.
  - ticket clause: it names a ticket/incidencia/incidente, or "caso"/"#" followed by a number
    ("¿En qué estado está el ticket 482?", "incidencias abiertas en Miami", "caso #12").
  - "caso" alone is not enough: "en caso de que el candidato se vaya" is a knowledge question.
  - a clause that only *talks about* tickets without asking for data is not a lookup (task 24): "los tickets de
    nómina de clientes retail ahora se resuelven en 24 h" is a statement the memory flow may care about, and "¿cómo
    cerramos los tickets del cliente de finanzas?" asks for a procedure (knowledge base + team memory), not for data.
    A ticket clause is a lookup when it has a ticket number, a lookup verb (revisa, consulta, muestra, lista…), a
    status (abiertas, en curso, resueltas…), "estado", "cuántos" or "hay" ("hay que" = "must" does not count).
From a ticket clause the planner extracts the typed tool input (id, or status/branch/category/origin filters).
`is_statement`: the message asks nothing (no "?", no interrogative or lookup opening) — it informs or corrects.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_TICKET_WORD = re.compile(r"\b(tickets?|incidencias?|incidentes?)\b")
_NUMBERED = re.compile(r"(?:\b(?:tickets?|incidencias?|incidentes?|casos?)\b\s*(?:n(?:um(?:ero)?)?[o.º°]?\s*)?#?\s*|#\s*)(\d{1,9})\b")
_CLAUSES = re.compile(r"(?<=[?.!])\s+|;\s*|,?\s+y\s+(?=¿|(?:qu[eé]|cu[aá]nt[oa]s?|cu[aá]l(?:es)?|c[oó]mo|d[oó]nde|cu[aá]ndo|dime|expl[ií]came)\b)",
                      re.IGNORECASE)

# Spanish words → Incident Manager values (services/api/app/incidents/models.py). Matched on accent-free text.
_STATUS = [(r"\babiert[oa]s?\b|\bpendientes?\b", "open"), (r"\ben (curso|progreso|proceso)\b", "in_progress"),
           (r"\bresuelt[oa]s?\b|\bcerrad[oa]s?\b", "resolved"), (r"\bdescartad[oa]s?\b", "discarded")]
_BRANCH = [(r"\bvalencia\b", "valencia_operations"), (r"\bmiami\b", "miami_office"), (r"\bcentral\b", "central"),
           (r"\bremot[oa]s?\b", "remote")]
_CATEGORY = [(r"\bquejas?\b|\breclamaci", "client_complaint"), (r"\bsla\b", "sla_breach"),
             (r"\bfallos? tecnic|\btecnic[oa]s?\b", "technical_failure"), (r"\bcandidat", "candidate_issue"),
             (r"\bcalidad de (los )?datos\b", "data_quality"), (r"\berror(es)? de proceso\b", "process_error"),
             (r"\bpersonal\b|\bplantilla\b", "staff_issue")]
_ORIGIN = [(r"\bde (los |un )?clientes?\b|\bdel cliente\b", "customer"), (r"\bde (la |una )?sede\b|\bsucursal", "branch"),
           (r"\binternas?\b", "internal")]


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def _first(patterns: list[tuple[str, str]], text: str) -> str | None:
    return next((value for pattern, value in patterns if re.search(pattern, text)), None)


_LOOKUP = re.compile(r"\b(revisa|consulta|comprueba|muestra|muestrame|ensena|ensename|lista|listame|busca|cuant[oa]s|estado|"
                     r"abiert[oa]s?|en curso|resuelt[oa]s?|cerrad[oa]s?|descartad[oa]s?|pendientes?|hay(?!\s+que))\b")
_INTERROGATIVE = re.compile(r"[?¿]|^\W*(revisa|consulta|comprueba|dime|muestra|ensena|lista|busca|explica|explicame|resume|cuant[oa]s?|que|cual(es)?|como|donde|cuando|por que|puede[ns]?|podemos|hay|es|son|tiene[ns]?)\b")


def is_ticket_clause(clause: str) -> bool:
    """A clause that asks the Incident Manager for data (see the module docstring)."""
    plain = _plain(clause)
    if _NUMBERED.search(plain):
        return True
    return bool(_TICKET_WORD.search(plain) and _LOOKUP.search(plain))


def is_statement(message: str) -> bool:
    return not any(_INTERROGATIVE.search(_plain(c)) for c in _CLAUSES.split(message) if c and c.strip())


def incident_query(clause: str) -> dict[str, Any]:
    plain = _plain(clause)
    numbered = _NUMBERED.search(plain)
    if numbered:
        return {"incident_id": int(numbered.group(1))}
    filters = {"status": _first(_STATUS, plain), "branch": _first(_BRANCH, plain),
               "category": _first(_CATEGORY, plain), "origin": _first(_ORIGIN, plain)}
    return {key: value for key, value in filters.items() if value}


def plan_sources(question: str) -> dict[str, Any]:
    """{"incident_query": dict | None, "rag_question": str | None, "is_statement": bool} — query or rag_question is set."""
    clauses = [c.strip() for c in _CLAUSES.split(question) if c and c.strip()]
    ticket = [c for c in clauses if is_ticket_clause(c)]
    knowledge = [c for c in clauses if not is_ticket_clause(c)]
    statement = is_statement(question)
    if not ticket:                                  # pure knowledge question: the RAG gets it unchanged
        return {"incident_query": None, "rag_question": question, "is_statement": statement}
    return {"incident_query": incident_query(" ".join(ticket)),
            "rag_question": " ".join(knowledge) if knowledge else None, "is_statement": statement}
