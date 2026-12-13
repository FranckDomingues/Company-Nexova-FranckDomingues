"""Validate docs/telemetry/event-schemas.json and its consistency with telemetry-plan.md.

Run from services/api (uses the project's uv environment plus jsonschema):
    env -u VIRTUAL_ENV uv run --with jsonschema python ../../docs/telemetry/check_event_schemas.py
Exits non-zero on the first failed group of checks.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

from jsonschema import Draft7Validator, FormatChecker

HERE = Path(__file__).resolve().parent
SCHEMA_PATH = HERE / "event-schemas.json"
PLAN_PATH = HERE / "telemetry-plan.md"

MANDATORY = {
    "inbound_order_created",
    "outbound_order_created",
    "stock_threshold_triggered",
    "direct_stock_edit_rejected",
    "kit_cost_variance_detected",
}
BRIEFING_FIELDS = ["office", "product_id", "product_category", "programme_id", "quantity", "currency"]
# Decisions of the capture task: everything the backoffice tracks goes through track() (source
# backoffice_web) and userId is the internal user id (UUID), with no pseudonymisation key.
BACKOFFICE_EVENTS = MANDATORY | {"inbound_order_rejected", "outbound_order_rejected"}
UUID_PATTERN = "^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
ENVELOPE = ["eventId", "timestamp", "sessionId", "userId", "event_type", "schemaVersion", "requestId", "properties"]
NAME_RE = re.compile(r"^[a-z]+(_[a-z]+)+$")

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def matching(validator: Draft7Validator, instance: dict) -> int:
    """How many oneOf branches accept the instance (must be exactly 1 for a valid event)."""
    schema = validator.schema
    count = 0
    for branch in schema["oneOf"]:
        sub = Draft7Validator({**branch, "definitions": schema["definitions"]}, format_checker=FormatChecker())
        if sub.is_valid(instance):
            count += 1
    return count


def main() -> int:
    doc = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft7Validator.check_schema(doc)
    validator = Draft7Validator(doc, format_checker=FormatChecker())
    events: dict[str, dict] = doc["definitions"]["events"]
    print(f"[ok] draft-07 schema is valid; {len(events)} event schemas")

    # 1. naming, envelope, allowlists
    for name, schema in events.items():
        check(bool(NAME_RE.match(name)), f"{name}: event_type is not entidad_accion snake_case")
        check(all(k in schema["required"] for k in ENVELOPE), f"{name}: envelope field missing from required")
        check(schema["additionalProperties"] is False, f"{name}: envelope is not closed")
        props = schema["properties"]["properties"]
        check(props.get("additionalProperties") is False, f"{name}: properties allowlist is not closed")
        check(sorted(props["properties"]) == sorted(schema["x-allowlist"]), f"{name}: x-allowlist differs from properties")
        for key in ("x-hypothesis", "x-decision", "x-delivery-reason", "x-pii", "x-instrumentation-point"):
            check(bool(schema.get(key)), f"{name}: {key} is empty")
        check(schema["x-delivery"] in ("stream", "batch"), f"{name}: x-delivery must be stream or batch")
        check(schema["x-classification"] in ("obligatorio", "oportunidad"), f"{name}: bad x-classification")

    # 2. BRIEFING mandatory events and their six fields
    declared_mandatory = {n for n, s in events.items() if s["x-classification"] == "obligatorio"}
    check(declared_mandatory == MANDATORY, f"mandatory set differs from BRIEFING: {sorted(declared_mandatory ^ MANDATORY)}")
    for name in MANDATORY:
        props = events[name]["properties"]["properties"]
        missing = [f for f in BRIEFING_FIELDS if f not in props["required"]]
        check(not missing, f"{name}: BRIEFING fields not required: {missing}")
        office = props["properties"]["office"]["enum"]
        check({"valencia", "miami"} <= set(office), f"{name}: office enum")
        check({"EUR", "USD"} <= set(props["properties"]["currency"]["enum"]), f"{name}: currency enum")
        check({"training_kit", "certification", "onboarding_equipment"} <= set(props["properties"]["product_category"]["enum"]),
              f"{name}: product_category enum")

    # 2b. capture-task decisions
    check(doc["definitions"]["envelope"]["userId"]["pattern"] == UUID_PATTERN, "userId must be the internal user UUID")
    for name in BACKOFFICE_EVENTS:
        check(events[name]["properties"]["source"] == {"const": "backoffice_web"}, f"{name}: must be emitted by the backoffice (track())")
    raw_texts = SCHEMA_PATH.read_text(encoding="utf-8") + PLAN_PATH.read_text(encoding="utf-8")
    check("TELEMETRY_PSEUDONYM_KEY" not in raw_texts and "usr_" not in raw_texts, "pseudonymisation key / usr_ ids must not appear")

    # 3. every example validates against exactly one schema
    for name, schema in events.items():
        for example in schema["examples"]:
            errors = sorted(validator.iter_errors(example), key=str)
            check(not errors, f"{name}: example invalid: {errors[:1]}")
            check(matching(validator, example) == 1, f"{name}: example matches {matching(validator, example)} schemas")

    # 4. negative cases must be rejected
    sample = copy.deepcopy(events["outbound_order_created"]["examples"][0])
    bad_cases = {}
    leak = copy.deepcopy(sample); leak["properties"]["assigned_to"] = "Jane Doe"; bad_cases["key outside allowlist"] = leak
    cur = copy.deepcopy(sample); cur["properties"]["currency"] = "USD"; bad_cases["currency incoherent with office"] = cur
    env = copy.deepcopy(sample); del env["requestId"]; bad_cases["envelope without requestId"] = env
    extra = copy.deepcopy(sample); extra["email"] = "x@example.com"; bad_cases["extra envelope key"] = extra
    ts = copy.deepcopy(sample); ts["timestamp"] = "12/12/2026 10:15"; bad_cases["non ISO 8601 timestamp"] = ts
    et = copy.deepcopy(sample); et["event_type"] = "OutboundOrderCreated"; bad_cases["unknown event_type"] = et
    cat = copy.deepcopy(sample); cat["properties"]["product_category"] = "hardware"; bad_cases["category outside BRIEFING"] = cat
    off = copy.deepcopy(sample); off["properties"]["office"] = "Valencia"; bad_cases["office not normalized"] = off
    anon = copy.deepcopy(events["user_login_failed"]["examples"][0]); anon["userId"] = sample["userId"]
    bad_cases["login_failed with userId"] = anon
    hashed = copy.deepcopy(sample); hashed["userId"] = "usr_" + "a" * 32; bad_cases["pseudonymised userId"] = hashed
    email_id = copy.deepcopy(sample); email_id["userId"] = "person@example.com"; bad_cases["email as userId"] = email_id
    api_src = copy.deepcopy(sample); api_src["source"] = "api"; bad_cases["mandatory event from the API"] = api_src
    for label, instance in bad_cases.items():
        check(not validator.is_valid(instance), f"negative case accepted: {label}")
    print(f"[ok] {len(bad_cases)} negative cases checked")

    # 5. the Markdown catalogue and the JSON agree
    plan = PLAN_PATH.read_text(encoding="utf-8")
    rows = re.findall(r"^\| \d+ \| `([a-z_]+)` \| ([^|]+) \| [^|]+ \| `[a-z_]+` \| (stream|batch) \|", plan, flags=re.M)
    md = {name: ("obligatorio" if "obligatorio" in cls else "oportunidad", delivery) for name, cls, delivery in rows}
    js = {name: (s["x-classification"], s["x-delivery"]) for name, s in events.items()}
    check(md == js, f"Markdown catalogue differs from JSON: {sorted(set(md.items()) ^ set(js.items()))}")
    for name, schema in events.items():
        allow = ", ".join(f"`{k}`" for k in schema["x-allowlist"])
        check(f"**Allowlist de `properties`:** {allow}" in plan, f"{name}: allowlist sheet missing or different in Markdown")
    block = re.search(r"Ejemplo completo \(`outbound_order_created`\):\s*```json\n(.*?)```", plan, flags=re.S)
    check(block is not None and validator.is_valid(json.loads(block.group(1))), "envelope example in Markdown is invalid")

    categories = sorted({s["x-category"] for s in events.values()})
    counts = {d: sum(s["x-delivery"] == d for s in events.values()) for d in ("stream", "batch")}
    print(f"[info] total={len(events)} obligatorio={len(declared_mandatory)} oportunidad={len(events) - len(declared_mandatory)}")
    print(f"[info] categories={categories} delivery={counts}")

    if failures:
        print("\n".join(f"[FAIL] {f}" for f in failures))
        return 1
    print("[ok] Markdown catalogue, allowlists and example match the JSON schemas")
    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
