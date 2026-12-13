"""Per-event contract check against event-schemas.json (JSON Schema draft-07).

`TelemetryEvent.model_validate` checks the envelope; this module checks the rest of the approved contract for
the event's own `event_type`: the closed `properties` allowlist, types, enums, ranges and patterns, the
office→currency rule, and the per-event envelope constraints (`source`, `schemaVersion`, non-null ids).

The API does not depend on the `jsonschema` package, so this is a small validator for exactly the draft-07
keywords the schema uses (`SUPPORTED_KEYWORDS`). tests/test_telemetry_contract.py fails if the schema starts
using any other keyword, and checks that every example in the schema is valid here.
The file is a copy of docs/telemetry/event-schemas.json written by docs/telemetry/build_telemetry_docs.py.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

SCHEMA_PATH = Path(__file__).with_name("event-schemas.json")

# Keywords this validator implements. Annotations (description, title, examples, x-*) are ignored.
SUPPORTED_KEYWORDS = frozenset({
    "type", "enum", "const", "pattern", "format", "minimum", "maximum", "exclusiveMinimum", "maxLength",
    "items", "minItems", "maxItems", "uniqueItems", "properties", "required", "additionalProperties",
    "allOf", "if", "then", "$ref",
})
ANNOTATIONS = frozenset({"description", "title", "examples", "$comment"})


@lru_cache(maxsize=1)
def load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def event_schemas() -> dict[str, dict[str, Any]]:
    return load_schema()["definitions"]["events"]


def _resolve(ref: str) -> dict[str, Any]:
    if not ref.startswith("#/"):
        raise ValueError(f"only local $ref is supported: {ref}")
    node: Any = load_schema()
    for part in ref[2:].split("/"):
        node = node[part]
    return node


_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


def _is_datetime(value: str) -> bool:
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _errors(schema: dict[str, Any], value: Any, path: str) -> list[str]:
    """Error messages name the location and the rule, never the offending value (it may be PII)."""
    if "$ref" in schema:
        return _errors(_resolve(schema["$ref"]), value, path)
    errors: list[str] = []
    if "type" in schema:
        allowed = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TYPES[t](value) for t in allowed):
            return [f"{path}: expected {'|'.join(allowed)}"]
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: not the expected constant")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: not in the allowed values")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: does not match the pattern")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
        if schema.get("format") == "date-time" and not _is_datetime(value):
            errors.append(f"{path}: not an ISO 8601 date-time")
    if _TYPES["number"](value):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: above {schema['maximum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            errors.append(f"{path}: must be greater than {schema['exclusiveMinimum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            errors.append(f"{path}: items are not unique")
        if "items" in schema:
            for index, item in enumerate(value):
                errors.extend(_errors(schema["items"], item, f"{path}[{index}]"))
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: required")
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append(f"{path}.{key}: not in the allowlist")
        for key, sub in props.items():
            if key in value:
                errors.extend(_errors(sub, value[key], f"{path}.{key}"))
    for sub in schema.get("allOf", []):
        errors.extend(_errors(sub, value, path))
    if "if" in schema and not _errors(schema["if"], value, path) and "then" in schema:
        errors.extend(_errors(schema["then"], value, path))
    return errors


def contract_errors(raw: dict[str, Any]) -> list[str]:
    """Problems of a raw event against its own event schema; [] when it complies."""
    event_type = raw.get("event_type")
    schema = event_schemas().get(event_type) if isinstance(event_type, str) else None
    if schema is None:
        return ["event_type: not in the approved catalogue"]
    return _errors(schema, raw, "$")


def used_keywords() -> set[str]:
    """All schema keywords used by the event schemas, following $ref (for the coverage test)."""
    found: set[str] = set()

    def walk(schema: Any) -> None:
        if isinstance(schema, list):
            for item in schema:
                walk(item)
        elif isinstance(schema, dict):
            for key, value in schema.items():
                if key.startswith("x-") or key in ANNOTATIONS:
                    continue
                found.add(key)
                if key == "properties":
                    walk(list(value.values()))
                elif key in {"items", "if", "then", "allOf"}:
                    walk(value)
                elif key == "$ref":
                    walk(_resolve(value))

    walk(list(event_schemas().values()))
    return found
