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


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Summarize guardrails in one local test-session JSONL file")
    parser.add_argument("trace_file")
    parser.add_argument("--trace-id", action="append", help="Restrict to these runs (repeatable)")
    args = parser.parse_args()
    print(json.dumps(summarize_session(args.trace_file, set(args.trace_id) if args.trace_id else None),
                     ensure_ascii=False, indent=2))
