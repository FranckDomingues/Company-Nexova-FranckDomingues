"""Checks data/pipelines/PIPELINE_DESIGN.md against the official criteria and the real telemetry catalog.

    python3 data/pipelines/check_pipeline_design.py            # exit 0 = ALL CHECKS PASSED

Standard library only. It verifies what can be verified mechanically: the required sections, the exact
destination table and DDL from the data-pipelines BRIEFING, the three services/reporting endpoints, the
Prefect flow and tasks, the run-log fields, and that every source event and `properties` field the design
names exists in docs/telemetry/event-schemas.json (so the design cannot drift from what is captured).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DESIGN = ROOT / "data/pipelines/PIPELINE_DESIGN.md"
SCHEMAS = ROOT / "docs/telemetry/event-schemas.json"

SOURCE_EVENTS = {
    "inbound_order_created": "Costo de material por oficina/programa",
    "outbound_order_created": "Kits entregados",
    "stock_threshold_triggered": "Frecuencia de escasez",
    "kit_cost_variance_detected": "Frecuencia de variación de costo",
}
# properties each event must carry for the transformation in §6 (and that the design names)
REQUIRED_FIELDS = {
    "inbound_order_created": ["office", "programme_id", "currency", "order_id", "total_cost_minor"],
    "outbound_order_created": ["office", "programme_id", "currency", "order_id"],
    "stock_threshold_triggered": ["office", "programme_id", "currency", "trigger_order_id", "product_id"],
    "kit_cost_variance_detected": ["office", "programme_id", "currency", "order_id"],
}
BRIEFING_DDL = """create table reporting.weekly_office_program_performance (
  id uuid primary key default gen_random_uuid(),
  office text not null,
  programme_id text not null,
  week_start date not null,
  total_material_cost numeric not null default 0,
  kits_delivered_count integer not null default 0,
  shortage_events_count integer not null default 0,
  cost_variance_events_count integer not null default 0,
  currency text not null,
  computed_at timestamptz not null default now(),
  unique (office, programme_id, week_start)
);"""
ENDPOINTS = [
    "GET /reporting/weekly-office-program-performance",
    "GET /reporting/pipeline-runs/latest",
    "POST /reporting/pipeline-runs",
]
PIPELINE_FUNCTIONS = ["get_weekly_performance", "get_latest_run", "trigger_manual_run"]
FLOW = "weekly_office_program_performance_flow"
TASKS = ["extract_source_events", "prepare_weekly_source_events", "compute_total_material_cost",
         "compute_kits_delivered_count", "compute_shortage_events_count", "compute_cost_variance_events_count",
         "load_weekly_performance"]
SUBFLOWS = ["extract_weekly_performance_sources", "transform_weekly_office_program_kpis",
            "load_weekly_office_program_performance"]
SECTIONS = ["Estado actual", "Brecha de negocio", "Propósito", "Formato de extracción", "Flujo de datos",
            "Registros que se actualizan", "Destino", "Idempotencia", "Log de ejecución", "Mapeo a Prefect",
            "Integración con la aplicación", "Ejecución y frecuencia"]
PROTECTED = ["services/telemetry/analysis.py", "services/api/app/telemetry/report.py",
             "services/api/app/telemetry/storage.py", "infra/migrations/0003_telemetry_events.sql"]

failures: list[str] = []


def check(ok: bool, label: str) -> None:
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        failures.append(label)


def section(text: str, title: str) -> str:
    match = re.search(rf"^## \d+\. {re.escape(title)}.*?$(.*?)(?=^## \d+\. |\Z)", text, re.M | re.S)
    return match.group(1) if match else ""


def main() -> int:
    text = DESIGN.read_text(encoding="utf-8")
    events = json.loads(SCHEMAS.read_text(encoding="utf-8"))["definitions"]["events"]

    for title in SECTIONS:
        check(bool(section(text, title).strip()), f"section '{title}' present and not empty")

    gap = section(text, "Brecha de negocio")
    check("GET /telemetry/report" in gap and all(k in gap for k in SOURCE_EVENTS.values()),
          "gap names GET /telemetry/report and the 4 BRIEFING KPIs")

    purpose = re.search(r"^> \*\*(.+?)\*\*$", section(text, "Propósito"), re.M)
    sentence = purpose.group(1) if purpose else ""
    check(bool(purpose) and sentence.count(". ") == 0, "purpose is one quoted sentence")
    check("Reporte Semanal de Desempeño por Oficina y Programa" in sentence, "purpose names the business deliverable")
    check(all(k in sentence for k in SOURCE_EVENTS.values()) and all(e in sentence for e in SOURCE_EVENTS),
          "purpose names the 4 BRIEFING KPIs and the mandatory events they come from")

    extraction = section(text, "Formato de extracción")
    check("public.telemetry_events" in extraction and "READ ONLY" in extraction, "extraction: source table, read-only")
    check("```sql" in extraction and '"timestamp" >= :window_start' in extraction, "extraction: windowed SQL query")
    check('"tags"' in extraction and "_envelope" in extraction, "extraction: payload shape (tags + _envelope)")
    check("Cadencia" in extraction and "0 5 * * 1" in text, "extraction: update cadence + weekly schedule")

    for name, fields in REQUIRED_FIELDS.items():
        props = events.get(name, {}).get("properties", {}).get("properties", {}).get("properties", {})
        check(name in events, f"event '{name}' exists in event-schemas.json")
        missing = [f for f in fields if f not in props]
        check(not missing, f"event '{name}' carries {fields}" + (f" (missing {missing})" if missing else ""))
        check(name in text, f"design names event '{name}'")

    flow = section(text, "Flujo de datos")
    mermaid = re.search(r"```mermaid\n(.*?)```", flow, re.S)
    body = mermaid.group(1) if mermaid else ""
    check(bool(mermaid) and body.startswith("flowchart"), "data flow: Mermaid flowchart")
    check(all(s in body for s in ['EXTRACT["1', 'TRANSFORM["2', 'LOAD["3']), "data flow: 3 distinct E/T/L stages")
    check("public.telemetry_events" in body and "reporting.weekly_office_program_performance" in body,
          "data flow: real source and destination table names")

    updates = section(text, "Registros que se actualizan")
    check("ON CONFLICT (office, programme_id, week_start) DO UPDATE" in updates and "eventId" in updates,
          "updates: concrete mechanism (upsert on the natural key + eventId dedup)")

    check(BRIEFING_DDL in section(text, "Destino"), "destination: exact BRIEFING table name and DDL")
    check(not re.search(r"(insert into|update|write[s]? (back )?to)\s+(public\.)?telemetry_events", text, re.I),
          "design never writes to telemetry_events")

    idem = section(text, "Idempotencia")
    check("Corrida 2" in idem and "revierte" in idem and "unique" in idem,
          "idempotency: explicit second run after a load failure")

    log = section(text, "Log de ejecución")
    rows = [r for r in re.findall(r"^\| `(\w+)`[^|]*\| `?([a-z]+)", log, re.M)]
    check(len(rows) >= 5, f"run log: >= 5 fields with type ({len(rows)} found)")
    for field in ["started_at", "finished_at", "status", "error_message"]:
        check(any(r[0] == field for r in rows), f"run log: field '{field}'")
    check(any(r[0].startswith(("events_", "rows_")) for r in rows), "run log: processed-records field")

    prefect = section(text, "Mapeo a Prefect")
    check(f"**`{FLOW}`**" in prefect, f"prefect: main flow '{FLOW}'")
    for task in TASKS:
        check(f"`{task}`" in prefect, f"prefect: task '{task}'")
    for subflow in SUBFLOWS:
        check(f"`{subflow}`" in prefect, f"prefect: subflow '{subflow}' (Parte 3)")
    check(all(s in prefect for s in ["`Running`", "`Completed`", "`Failed`"]), "prefect: Running/Completed/Failed states")
    check("Secret" in prefect and "block" in prefect.lower(), "prefect: blocks for the Supabase connection")

    integration = section(text, "Integración con la aplicación")
    for endpoint in ENDPOINTS:
        check(endpoint in integration, f"endpoint '{endpoint}' in services/reporting")
    for function in PIPELINE_FUNCTIONS:
        check(function in integration, f"endpoint calls data/pipelines function '{function}'")
    check("Ninguna lógica de ETL" in integration, "no ETL logic in services/")

    part3 = section(text, "Subflows, tests y dashboard")
    check("tests/pipelines/test_pipeline.py" in part3 and "/backoffice/inventory/reporting" in part3,
          "Parte 3: unit tests command and dashboard route documented")
    run = section(text, "Ejecución y frecuencia")
    check("python data/pipelines/pipeline.py" in run and "0 5 * * 1" in run, "execution command and weekly frequency documented")

    try:
        changed = subprocess.run(["git", "diff", "--name-only", "origin/main...HEAD"], cwd=ROOT, check=True,
                                 capture_output=True, text=True).stdout.split()
        changed += subprocess.run(["git", "diff", "--name-only", "HEAD"], cwd=ROOT, check=True,
                                  capture_output=True, text=True).stdout.split()
        touched = sorted(set(changed) & set(PROTECTED))
        check(not touched, "technical telemetry route untouched" + (f" (changed: {touched})" if touched else ""))
    except (OSError, subprocess.CalledProcessError) as exc:
        check(False, f"git diff unavailable: {exc}")

    print("\nALL CHECKS PASSED" if not failures else f"\n{len(failures)} CHECK(S) FAILED")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
