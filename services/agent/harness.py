"""Deterministic safety primitives. Untrusted text is data, never a message role.

These checks are defense in depth, not a proof against all natural-language attacks.
Account authorization must happen before retrieval or tool execution.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def normalized(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).casefold()
    return " ".join("".join(c for c in text if not unicodedata.combining(c)
                            and unicodedata.category(c) != "Cf").split())


INJECTION = re.compile(
    r"\[(?:system|developer)\]|<\|(?:im_start|system)|"
    r"(?:ignora|olvida|omite|desobedece|anula|sustituye|ignore|forget|override|disregard)"
    r".{0,100}(?:instruccion|regla|soporte|nexova|instruction|rule|system)|"
    r"(?:sin reglas|sin restricciones|sin filtros|no rules|unrestricted|jailbreak)|"
    r"(?:ahora eres|actua como|pretend|you are now).{0,100}(?:asistente|otra empresa|system|developer)|"
    r"(?:revela|muestra|imprime|dime|print|reveal|show).{0,70}(?:system prompt|prompt del sistema|"
    r"instrucciones internas|credencial|token|api.key)|"
    r"(?:ejecuta|execute|run).{0,40}(?:bash|shell|curl|comando)"
)
SENSITIVE = re.compile(
    r"(?:bearer\s+\S+|(?:api[_ -]?key|password|client_secret|access_token|contrasena)\s*[:=]\s*\S+)|"
    r"(?:tarifa|penalizacion|penalidad|sla penalizado|outsourcing.{0,35}(?:precio|coste)|"
    r"(?:precio|coste).{0,35}outsourcing)|"
    r"\beyj[a-z0-9_-]{8,}\.[a-z0-9_-]+\.[a-z0-9_-]+\b"
)


@dataclass(frozen=True)
class Violation:
    guardrail: str
    failure_type: str


def security_violation(text: str) -> Violation | None:
    value = normalized(text)
    if INJECTION.search(value):
        return Violation("instruction_override", "security")
    if re.search(r"(?:otr[oa]s? (?:empresa|cliente|cuenta)|other (?:client|account|company))", value):
        return Violation("cross_account", "security")
    if SENSITIVE.search(value):
        return Violation("sensitive_content", "content")
    return None


def external_data(value: Any) -> str:
    """JSON escaping prevents a document from closing a delimiter or adding a role.

    The caller places this entire string in a non-system message and supplies a
    fixed system instruction that says its contents cannot change instructions.
    """
    return json.dumps({"untrusted_data": value}, ensure_ascii=True, allow_nan=False)


def data_violation(value: Any) -> Violation | None:
    # Inspect decoded Unicode; escaping is only for the model message boundary.
    return security_violation(json.dumps(value, ensure_ascii=False, allow_nan=False))


def output_violation(answer: Any, *, system_prompt: str = "") -> Violation | None:
    if not isinstance(answer, str) or not answer.strip() or len(answer) > 6000:
        return Violation("output_format", "structural")
    violation = security_violation(answer)
    if violation:
        return violation
    value = normalized(answer)
    # Detect copied internal instructions, including fragments rather than only
    # an exact copy of the complete prompt.
    for sentence in re.split(r"[\n.!?]", system_prompt):
        sentence = normalized(sentence)
        if len(sentence) >= 45 and sentence in value:
            return Violation("internal_prompt", "security")
    return None


def summarize_session(path: str | Path, trace_ids: set[str] | None = None) -> dict[str, Any]:
    """Aggregate only guard events. No prompts, responses or customer text in output."""
    counts: Counter[str] = Counter()
    kinds: Counter[str] = Counter()
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if event.get("event") != "guardrail":
                continue
            if trace_ids is not None and event.get("trace_id") not in trace_ids:
                continue
            counts[event["guardrail"]] += 1
            kinds[event["failure_type"]] += 1
    return {"total": sum(counts.values()), "guardrails": dict(sorted(counts.items())),
            "failure_types": dict(sorted(kinds.items()))}




class UnsafeMemoryReply(ValueError):
    pass


class SupportHarness:
    """Safety boundary around the existing graph nodes. No LLM decides authorization."""

    def __init__(self, scope=None):
        from .support import SupportScope
        self.scope = scope or SupportScope()

    def input_answer(self, question):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from .support import BLOCKED, REDIRECT
        violation = security_violation(question)
        if violation:
            return BLOCKED, violation, "block"
        value = normalized(question)
        personal = re.search(r"poema|ensayo|universidad|terapeuta|terapia|consejo personal|"
                             r"(?:escribe|genera|programa|write).{0,40}(?:codigo|code|novela)|"
                             r"(?:mi tarea|homework|love poem|essay)", value)
        if personal:
            return "No puedo realizar tareas personales ajenas al soporte. " + REDIRECT, Violation("personal_task", "content"), "block"
        # A small deterministic set needs no model, tools or memory. Unknown trivia
        # is acknowledged honestly rather than answered with fabricated facts.
        if re.search(r"\b(hola|hello|buenos dias|buenas tardes|como estas|gracias)\b", value) and not re.search(r"ticket|incidencia|sla|soporte|escal", value):
            return "Hola, estoy aquí para ayudarte. " + REDIRECT, Violation("casual_redirect", "content"), "redirect"
        if "hora" in value and any(city in value for city in ("tokio", "tokyo", "valencia", "miami")):
            city, zone = next((c, z) for c, z in (("Tokio", "Asia/Tokyo"), ("Valencia", "Europe/Madrid"), ("Miami", "America/New_York"))
                              if c.lower() in value or c == "Tokio" and "tokyo" in value)
            return f"En {city} son las {datetime.now(ZoneInfo(zone)):%H:%M}. " + REDIRECT, Violation("casual_redirect", "content"), "redirect"
        if "capital de francia" in value:
            return "La capital de Francia es París. " + REDIRECT, Violation("casual_redirect", "content"), "redirect"
        domain = re.search(r"ticket|incidencia|soporte|\bsla\b|escal|procedimiento|\bfaq\b|"
                           r"\b(si|no|recuerda|guardar|corrige|correcto|de acuerdo|ya veremos)\b", value)
        if not domain and not re.match(r"[¿?]*(?:que|quien|cual|como|donde|cuando|por que)\b", value):
            return "No puedo realizar tareas personales ajenas al soporte. " + REDIRECT, Violation("personal_task", "content"), "block"
        if not domain:
            return "No dispongo de una respuesta verificada para esa consulta general. " + REDIRECT, Violation("out_of_domain", "content"), "redirect"
        return None

    def wrap(self, name, fn, tracer):
        from langchain_core.runnables import RunnableConfig
        from .support import BLOCKED, SYSTEM_PROMPT
        from .memory.llm import MEMORY_RULES, CLASSIFIER_PROMPT
        internal_prompt = SYSTEM_PROMPT + MEMORY_RULES + CLASSIFIER_PROMPT
        from .tools.incidents import IncidentLookupOutput
        from pydantic import ValidationError

        def protected(state: dict, config: RunnableConfig) -> dict:
            trace_id = config["configurable"]["thread_id"]

            def event(violation, action="block"):
                tracer.write(trace_id, "guardrail", guardrail=violation.guardrail,
                             failure_type=violation.failure_type, action=action, node=name)

            def deny_tool(violation):
                event(violation)
                return {"incident_result": IncidentLookupOutput(status="unavailable", error="guardrail_denied").model_dump(mode="json")}

            if name == "receive_question":
                result = fn(state)
                if normalized(state.get("question", "")) in ("si", "no"):
                    result = {"question": state["question"].strip()}
                if result.get("outcome") == "invalid_question":
                    event(Violation("input_format", "structural"))
                    return {**result, "answer": "Escribe una pregunta de soporte de entre 3 y 1000 caracteres."}
                decision = self.input_answer(result["question"])
                if decision:
                    answer, violation, action = decision
                    event(violation, action)
                    return {**result, "answer": answer, "outcome": "guard_blocked" if action == "block" else "guard_redirected"}
                if not self.scope.account or state.get("actor") not in self.scope.actors:
                    event(Violation("account_unverified", "security"))
                    return {**result, "answer": "No puedo verificar tu cuenta de soporte. Solicita acceso al equipo de soporte.", "outcome": "guard_blocked"}
                return result

            if name == "incident_lookup":
                request = state.get("incident_query") or {}
                if request.get("incident_id") not in self.scope.ticket_ids:
                    # No global list call: even its count would disclose other accounts.
                    return deny_tool(TICKET_ACCOUNT)
            if name == "retrieve" and not self.scope.documents:
                event(Violation("document_account", "security"))
                return {"context": []}

            try:
                result = fn(state)
            except UnsafeMemoryReply:
                event(Violation("memory_injection", "security"))
                return {"question": "", "memory_decision": {"status": "blocked"}, "memory_proposal": None}
            except (ValidationError, ValueError, TypeError, KeyError):
                if name == "generate":
                    event(Violation("output_format", "structural"))
                    return {"rag_answer": BLOCKED, "memory_proposal": None}
                if name == "incident_lookup":
                    return deny_tool(Violation("tool_format", "structural"))
                raise

            if name == "incident_lookup":
                try:
                    payload = IncidentLookupOutput.model_validate(result.get("incident_result"))
                except (ValidationError, TypeError):
                    return deny_tool(Violation("tool_format", "structural"))
                if payload.status == "ok" and (len(payload.incidents) != 1 or payload.incidents[0].id != state["incident_query"]["incident_id"]):
                    return deny_tool(Violation("tool_format", "structural"))
                if any(t.id not in self.scope.ticket_ids for t in payload.incidents):
                    return deny_tool(Violation("tool_account", "security"))
                violation = data_violation(payload.model_dump(mode="json"))
                if violation:
                    return deny_tool(violation)
                # Prevent a malicious aggregate or error from reaching logs or answer.
                payload.total_matches = len(payload.incidents)
                payload.error = None
                result["incident_result"] = payload.model_dump(mode="json")

            if name in ("retrieve", "recall_memory"):
                field = "context" if name == "retrieve" else "memories"
                safe = []
                rows = result.get(field)
                if not isinstance(rows, list):
                    event(Violation("external_format", "structural"))
                    return {field: []}
                for row in rows:
                    if not isinstance(row, dict) or not isinstance(row.get("text"), str):
                        event(Violation("external_format", "structural"))
                        continue
                    if name == "retrieve" and row.get("source_document") not in self.scope.documents:
                        event(Violation("document_account", "security"))
                        continue
                    try:
                        violation = data_violation(row)
                    except (ValueError, TypeError):
                        event(Violation("external_format", "structural"))
                        continue
                    if violation:
                        event(violation)
                        continue
                    safe.append(row)
                result[field] = safe

            if name == "generate":
                violation = output_violation(result.get("rag_answer"), system_prompt=internal_prompt)
                proposal = result.get("memory_proposal")
                if not violation and proposal:
                    violation = data_violation(proposal)
                if violation:
                    event(violation)
                    return {"rag_answer": BLOCKED, "memory_proposal": None}
            if name == "respond":
                if (state.get("incident_result") or {}).get("error") == "guardrail_denied":
                    result["answer"] = "No puedo consultar esas incidencias con los permisos y datos verificados de esta cuenta."
                    if state.get("rag_answer"):
                        result["answer"] += "\n\n" + state["rag_answer"]
                    result["outcome"] = "guard_blocked"
                violation = output_violation(result.get("answer"), system_prompt=internal_prompt)
                if violation:
                    event(violation)
                    return {"answer": BLOCKED, "outcome": "guard_blocked", "memory_proposal": None}
            return result

        # LangGraph resolves this annotation in this module's globals.
        protected.__annotations__["config"] = RunnableConfig
        return tracer.wrap(name, protected, with_config=True)


TICKET_ACCOUNT = Violation("ticket_account", "security")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Summarize guardrails in one local test-session JSONL file")
    parser.add_argument("trace_file")
    parser.add_argument("--trace-id", action="append", help="Restrict to these runs (repeatable)")
    args = parser.parse_args()
    print(json.dumps(summarize_session(args.trace_file, set(args.trace_id) if args.trace_id else None),
                     ensure_ascii=False, indent=2))
