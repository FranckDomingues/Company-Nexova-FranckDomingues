"""Business performance pipeline — "Reporte Semanal de Desempeño por Oficina y Programa" (Prefect 3).

Reads public.telemetry_events (read only) and writes reporting.weekly_office_program_performance, the
destination table of the data-pipelines BRIEFING §5, plus one row per run in reporting.pipeline_runs.
Design: data/pipelines/PIPELINE_DESIGN.md. It never writes to telemetry_events and does not touch
services/telemetry/analysis.py or GET /telemetry/report.

Run (from the repository root; REPORTING_DATABASE_URL or DATABASE_URL must point at PostgreSQL with
migrations 0003 and 0005 applied):

    python data/pipelines/pipeline.py                         # manual run: current ISO week + the previous one
    python data/pipelines/pipeline.py --trigger scheduled     # the Monday run: the closed week + the previous one
    python data/pipelines/pipeline.py --week-start 2026-12-07 --lookback-weeks 1
    python data/pipelines/pipeline.py --backfill-from 2026-11-02 --backfill-to 2026-12-07
    python data/pipelines/pipeline.py --serve                 # long-running: cron "0 5 * * 1" (Monday 05:00 UTC)

Structure (Parte 3): the main flow only coordinates the run log and four subflows, one per stage —
    extract_weekly_performance_sources → transform_weekly_office_program_kpis → load_weekly_office_program_performance
    (+ export_weekly_performance_snapshot, optional, return_state=True)
Each subflow takes and returns plain values and can be called on its own. Unit tests: tests/pipelines/.

Reporting cycle: weekly, fresh on Monday morning for Valencia and Miami (BRIEFING §1).
Exit codes: 0 completed · 1 failed · 2 another run is already in progress.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for extra in (HERE, REPO / "data" / "process"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

# --no-prefect (or PIPELINE_NO_PREFECT=1): Prefect is never imported; no_prefect.py provides the same decorators
# with the same retries and return_state semantics. Used by the nightly cron job on the VPS (task 14), where
# a once-a-day run needs no Prefect server and every MB of RAM counts. Decided before the decorators run.
NO_PREFECT = os.environ.get("PIPELINE_NO_PREFECT") == "1" or (__name__ == "__main__" and "--no-prefect" in sys.argv[1:])
if NO_PREFECT:
    from no_prefect import NO_CACHE, flow, get_run_logger, runtime_flow_run, task  # noqa: E402
else:
    from prefect import flow, get_run_logger, task  # noqa: E402
    from prefect.cache_policies import NO_CACHE  # noqa: E402
    from prefect.runtime import flow_run as runtime_flow_run  # noqa: E402

import reporting_store as store  # noqa: E402
import weekly_office_program_performance as kpis  # noqa: E402

SECRET_BLOCK = "nexova-supabase-reporting"      # Prefect Secret block: the Supabase pooler URI
CONFIG_VARIABLE = "nexova_reporting_config"      # Prefect Variable: business parameters (JSON)
DEFAULT_CONFIG = {"lookback_weeks": 2, "stale_run_minutes": store.STALE_RUN_MINUTES}
EVAL_DIR = Path(os.environ.get("PIPELINE_EVAL_DIR", REPO / "data" / "eval" / "output"))
TRANSFORM_CACHE_TTL = timedelta(hours=1)


# ---------------------------------------------------------------- configuration (Prefect blocks / variables)
def reporting_engine():
    """The Secret block when it exists (production worker), otherwise REPORTING_DATABASE_URL / DATABASE_URL."""
    if NO_PREFECT:
        return store.make_engine()
    try:
        from prefect.blocks.system import Secret

        return store.make_engine(Secret.load(SECRET_BLOCK).get())
    except (ValueError, ImportError):
        return store.make_engine()


def reporting_config() -> dict[str, Any]:
    if NO_PREFECT:
        return dict(DEFAULT_CONFIG)
    try:
        from prefect.variables import Variable

        value = Variable.get(CONFIG_VARIABLE, default=None)
    except Exception:  # no API reachable: defaults
        value = None
    return {**DEFAULT_CONFIG, **(value if isinstance(value, dict) else {})}


# ---------------------------------------------------------------- tasks
# Retries: the database is Supabase behind the transaction pooler; the failures seen in practice are
# dropped pooler connections and short timeouts that clear in seconds. 3 retries with 10/30/90 s backoff
# cover ~2 minutes of transient trouble; anything longer is a real incident and the run must fail (and be
# visible in reporting.pipeline_runs) rather than keep the Monday report waiting.
DB_RETRIES = 3
DB_RETRY_DELAYS = [10, 30, 90]


def retry_unless_already_running(task, task_run, state) -> bool:
    """Another active run is a decision, not a transient error: never retry it."""
    return not isinstance(state.result(raise_on_failure=False), store.RunAlreadyRunning)


@task(name="start_pipeline_run", retries=DB_RETRIES, retry_delay_seconds=DB_RETRY_DELAYS,
      retry_condition_fn=retry_unless_already_running, cache_policy=NO_CACHE)
def start_pipeline_run(engine, trigger: str, week_start: date | None, lookback_weeks: int,
                       requested_by: str | None, run_id: str | None, stale_minutes: int) -> dict[str, Any]:
    """Register the run (or adopt the one the API already registered) and return its window."""
    flow_run_id = runtime_flow_run.id
    if run_id is None:
        window_start, window_end = store.resolve_window(week_start, lookback_weeks, trigger)
        run_id = store.start_run(engine, trigger, window_start, window_end, requested_by, stale_minutes)
    else:
        window_start, window_end, trigger, requested_by = store.run_window(engine, run_id)
    store.update_run(engine, run_id, phase="extract", prefect_flow_run_id=flow_run_id)
    return {"run_id": run_id, "window_start": window_start, "window_end": window_end, "trigger": trigger}


# EXTRACT and LOAD tasks talk to the database: retries (see above).
@task(name="extract_source_events", retries=DB_RETRIES, retry_delay_seconds=DB_RETRY_DELAYS, cache_policy=NO_CACHE)
def extract_source_events(engine, window_start: date, window_end: date):
    """EXTRACT — the 4 source event types of the window from telemetry_events (READ ONLY)."""
    return store.extract_events(engine, window_start, window_end)


@task(name="count_domain_orders", retries=DB_RETRIES, retry_delay_seconds=DB_RETRY_DELAYS, cache_policy=NO_CACHE)
def count_domain_orders(engine, window_start: date, window_end: date) -> dict:
    """EXTRACT (reconciliation) — real orders per office/week in inventory_asset_entries / _exits."""
    return store.count_domain_orders(engine, window_start, window_end)


def transform_cache_key(context, parameters: dict[str, Any]) -> str:
    """Cache key of prepare_weekly_source_events: the exact input it would prepare.

    = the window + the sorted telemetry_events ids extracted (+ the transformation's own source code). The
    source table is append-only, so the same ids mean the same rows; any new or late event changes the key.
    Valid for 1 hour (cache_expiration): a re-run within the hour over unchanged data reuses the result.
    """
    raw = parameters["raw"]
    ids = ",".join(sorted(map(str, raw["id"]))) if len(raw) else ""
    code = Path(kpis.__file__).read_bytes()
    digest = hashlib.sha256(f"{parameters['window_start']}|{parameters['window_end']}|{ids}".encode() + code)
    return f"prepare_weekly_source_events-{digest.hexdigest()}"


# TRANSFORM tasks. Deterministic, so no retries (a retry would compute the same thing). The expensive one —
# flatten the JSON tags, deduplicate and validate every event — is cached; each KPI of BRIEFING §2 is its own
# task over the prepared events, so each one can be tested alone (tests/pipelines/test_pipeline.py).
@task(name="prepare_weekly_source_events", cache_key_fn=transform_cache_key, cache_expiration=TRANSFORM_CACHE_TTL,
      persist_result=True)
def prepare_weekly_source_events(raw, window_start: date, window_end: date):
    """flatten → the 4 source types → deduplicate (eventId, then order) → validate → ISO week (§6 steps 1–5)."""
    return kpis.prepare_source_events(raw)


@task(name="compute_total_material_cost", cache_policy=NO_CACHE)
def compute_total_material_cost(valid):
    """KPI Costo de material por oficina/programa → total_material_cost."""
    return kpis.total_material_cost(valid)


@task(name="compute_kits_delivered_count", cache_policy=NO_CACHE)
def compute_kits_delivered_count(valid):
    """KPI Kits entregados → kits_delivered_count."""
    return kpis.kits_delivered_count(valid)


@task(name="compute_shortage_events_count", cache_policy=NO_CACHE)
def compute_shortage_events_count(valid):
    """KPI Frecuencia de escasez → shortage_events_count."""
    return kpis.shortage_events_count(valid)


@task(name="compute_cost_variance_events_count", cache_policy=NO_CACHE)
def compute_cost_variance_events_count(valid):
    """KPI Frecuencia de variación de costo → cost_variance_events_count."""
    return kpis.cost_variance_events_count(valid)


@task(name="assemble_weekly_office_program_rows", cache_policy=NO_CACHE)
def assemble_weekly_office_program_rows(valid, cost, kits, shortages, variances):
    """One destination row per office × programme_id × week, with the office currency (§6 steps 6–8)."""
    return kpis.assemble_weekly_rows(valid, cost, kits, shortages, variances)


# Retries: the load is idempotent (one transaction + upsert on the BRIEFING's unique key), so retrying
# after a failed attempt can never duplicate rows. 2 retries 60 s apart: a lock wait or pooler drop.
@task(name="load_weekly_performance", retries=2, retry_delay_seconds=60, cache_policy=NO_CACHE)
def load_weekly_performance(engine, rows: list[dict[str, Any]], weeks: list[date], fault: str | None) -> dict[str, int]:
    """LOAD — upsert into reporting.weekly_office_program_performance in one transaction (§9)."""
    return store.load_weekly_rows(engine, rows, weeks, fault=fault)


@task(name="export_eval_snapshot", cache_policy=NO_CACHE)
def export_eval_snapshot(rows: list[dict[str, Any]], run_id: str, fault: str | None) -> str:
    """OPTIONAL — JSON snapshot of the computed rows in data/eval/output/ for validation; not critical."""
    if fault == "snapshot":
        raise RuntimeError("fault injection: eval snapshot failed")
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    path = EVAL_DIR / f"weekly_office_program_performance-{run_id}.json"
    path.write_text(json.dumps(rows, default=str, indent=2, ensure_ascii=False), encoding="utf-8")
    return str(path)


@task(name="finish_pipeline_run", retries=DB_RETRIES, retry_delay_seconds=DB_RETRY_DELAYS, cache_policy=NO_CACHE)
def finish_pipeline_run(engine, run_id: str, fields: dict[str, Any]) -> None:
    store.finish_run(engine, run_id, **fields)


# ---------------------------------------------------------------- helpers
def to_load_rows(frame) -> list[dict[str, Any]]:
    return [{**row, "week_start": row["week_start"]} for row in frame.to_dict(orient="records")]


def reconciliation(domain: dict | None, error: str | None, events: dict) -> dict[str, Any]:
    """Real orders (domain tables) vs valid order events, per office and week. A gap = lost capture
    (e.g. products without programme_id, which emit no inventory events)."""
    if error is not None:
        return {"status": "unavailable", "error": error}
    offices: dict[str, dict[str, dict[str, int]]] = {}
    for source in (domain or {}, events):
        for office, weeks in source.items():
            for week, counts in weeks.items():
                offices.setdefault(office, {}).setdefault(week, {}).update(counts)
    gaps = 0
    for weeks in offices.values():
        for counts in weeks.values():
            for kind in ("inbound", "outbound"):
                counts.setdefault(f"{kind}_orders", 0)
                counts.setdefault(f"{kind}_events", 0)
                counts[f"{kind}_gap"] = counts[f"{kind}_orders"] - counts[f"{kind}_events"]
                gaps += abs(counts[f"{kind}_gap"])
    return {"status": "ok" if gaps == 0 else "gap", "by_office_week": offices}


# ---------------------------------------------------------------- subflows (Parte 3)
# One subflow per stage of PIPELINE_DESIGN.md §4. Explicit inputs (window dates, rows) and outputs (dicts);
# no globals between them. Each opens its own engine (reporting_engine), so each can run on its own:
#   extract_weekly_performance_sources(date(2026, 12, 7), date(2026, 12, 14))
@flow(name="extract_weekly_performance_sources")
def extract_weekly_performance_sources(window_start: date, window_end: date) -> dict[str, Any]:
    """EXTRACT — the 4 source events of the window (telemetry_events, READ ONLY) and the real orders of the
    domain tables for the reconciliation. → {"raw", "domain_orders", "domain_error"}"""
    engine = reporting_engine()
    raw = extract_source_events(engine, window_start, window_end)
    # Explicitly handled failure: the reconciliation only enriches the run log, so if it fails after its
    # retries the subflow reports it and the run continues instead of losing the Monday report.
    domain_state = count_domain_orders(engine, window_start, window_end, return_state=True)
    if domain_state.is_completed():
        return {"raw": raw, "domain_orders": domain_state.result(), "domain_error": None}
    error = domain_state.message or "count_domain_orders failed"
    get_run_logger().warning("reconciliation unavailable: %s", error)
    return {"raw": raw, "domain_orders": None, "domain_error": error}


@flow(name="transform_weekly_office_program_kpis")
def transform_weekly_office_program_kpis(raw, window_start: date, window_end: date) -> dict[str, Any]:
    """TRANSFORM — the four BRIEFING KPIs per office × programme_id × ISO week. No I/O.
    → {"rows": destination rows, "stats": TransformStats}"""
    valid, stats = prepare_weekly_source_events(raw, window_start, window_end)
    frame = assemble_weekly_office_program_rows(
        valid,
        compute_total_material_cost(valid),
        compute_kits_delivered_count(valid),
        compute_shortage_events_count(valid),
        compute_cost_variance_events_count(valid),
    )
    return {"rows": to_load_rows(frame), "stats": stats}


@flow(name="load_weekly_office_program_performance")
def load_weekly_office_program_performance(rows: list[dict[str, Any]], window_start: date, window_end: date,
                                           fault: str | None = None) -> dict[str, int]:
    """LOAD — upsert the recomputed weeks into reporting.weekly_office_program_performance (§9, one transaction).
    → {"rows_upserted", "rows_unchanged", "rows_removed"}"""
    return load_weekly_performance(reporting_engine(), rows, store.weeks_in(window_start, window_end), fault)


@flow(name="export_weekly_performance_snapshot")
def export_weekly_performance_snapshot(rows: list[dict[str, Any]], run_id: str, fault: str | None = None) -> str:
    """OPTIONAL — JSON snapshot of the computed rows (data/eval/output/). Invoked with return_state=True."""
    return export_eval_snapshot(rows, run_id, fault)


# ---------------------------------------------------------------- main flow
@flow(name="weekly_office_program_performance_flow")
def weekly_office_program_performance_flow(week_start: date | None = None, lookback_weeks: int | None = None,
                                           trigger: str = "manual", requested_by: str | None = None,
                                           run_id: str | None = None) -> dict[str, Any]:
    """Coordinates extract → transform → load (+ the optional snapshot) and the run log; no ETL logic here."""
    logger = get_run_logger()
    config = reporting_config()
    engine = reporting_engine()
    fault = os.environ.get("PIPELINE_FAULT_INJECTION") or None  # test hook only: load_after_upsert | snapshot
    run = start_pipeline_run(engine, trigger, week_start, lookback_weeks or config["lookback_weeks"],
                             requested_by, run_id, config["stale_run_minutes"])
    run_id, window_start, window_end = run["run_id"], run["window_start"], run["window_end"]
    logger.info("run %s (%s): weeks %s → %s", run_id, run["trigger"], window_start, window_end)
    try:
        extracted = extract_weekly_performance_sources(window_start, window_end)
        raw = extracted["raw"]

        store.update_run(engine, run_id, phase="transform", events_extracted=len(raw))
        transformed = transform_weekly_office_program_kpis(raw, window_start, window_end)
        rows, stats = transformed["rows"], transformed["stats"]
        store.update_run(engine, run_id, phase="load", events_deduplicated=stats.events_deduplicated,
                         events_rejected=stats.events_rejected, rows_computed=len(rows),
                         source_max_timestamp=stats.source_max_timestamp)

        loaded = load_weekly_office_program_performance(rows, window_start, window_end, fault)

        # Optional, non-critical subflow: invoked with return_state=True so its failure never stops the run.
        snapshot_state = export_weekly_performance_snapshot(rows, run_id, fault, return_state=True)
        optional = {"export_eval_snapshot": {"state": snapshot_state.type.value,
                                             "message": None if snapshot_state.is_completed() else snapshot_state.message}}
        if snapshot_state.is_completed():
            path = Path(snapshot_state.result())
            optional["export_eval_snapshot"]["path"] = str(path.relative_to(REPO)) if path.is_relative_to(REPO) else str(path)
        else:
            logger.warning("optional step export_weekly_performance_snapshot failed: %s", snapshot_state.message)

        summary = {
            "events_extracted": len(raw), "events_deduplicated": stats.events_deduplicated,
            "events_rejected": stats.events_rejected, "rows_computed": len(rows),
            "rows_upserted": loaded["rows_upserted"], "rows_removed": loaded["rows_removed"],
            "source_max_timestamp": stats.source_max_timestamp,
            "reconciliation": reconciliation(extracted["domain_orders"], extracted["domain_error"],
                                             stats.valid_order_events),
            "optional_steps": optional,
            "error_details": {"rejected_event_ids": stats.rejected_event_ids, "reasons": stats.rejection_reasons}
            if stats.events_rejected else None,
        }
        finish_pipeline_run(engine, run_id, summary)
    except BaseException as exc:  # also SystemExit from SIGTERM (see main): the run row never stays 'running'
        store.fail_run(engine, run_id, f"{exc.__class__.__name__}: {exc}", {"flow_run_id": str(runtime_flow_run.id) if runtime_flow_run.id else None})
        raise
    result = {"run_id": run_id, "status": "completed", "window_start": window_start, "window_end": window_end,
              **{k: v for k, v in summary.items() if k not in ("reconciliation", "optional_steps", "error_details")},
              "rows_unchanged": loaded["rows_unchanged"], "reconciliation_status": summary["reconciliation"]["status"],
              "optional_steps": optional}
    logger.info("run %s completed: %s", run_id, json.dumps(result, default=str))
    return result


@flow(name="backfill_weekly_office_program_performance")
def backfill_weekly_office_program_performance(from_week: date, to_week: date) -> dict[str, Any]:
    """Recompute a range of ISO weeks in one run (after a correction or to load history)."""
    if from_week > to_week:
        raise ValueError("from_week must not be after to_week")
    weeks = (store.monday(to_week) - store.monday(from_week)).days // 7 + 1
    return weekly_office_program_performance_flow(week_start=store.monday(to_week), lookback_weeks=weeks,
                                                  trigger="backfill")


# ---------------------------------------------------------------- CLI
def _terminate(signum, _frame):
    """SIGTERM (a scheduler or the nightly job stopping this process) → SystemExit, so the flow's except
    block records the run as failed instead of leaving it 'running' until the stale timeout."""
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    signal.signal(signal.SIGTERM, _terminate)
    parser = argparse.ArgumentParser(description="Weekly office × programme business performance pipeline")
    parser.add_argument("--week-start", type=date.fromisoformat, help="last ISO week to recompute (a Monday)")
    parser.add_argument("--lookback-weeks", type=int, help="weeks to recompute ending at --week-start (default 2)")
    parser.add_argument("--trigger", choices=["manual", "scheduled"], default="manual")
    parser.add_argument("--requested-by", help="user_uuid of who triggered the run (never an email)")
    parser.add_argument("--run-id", help="adopt a run already registered by POST /reporting/pipeline-runs")
    parser.add_argument("--backfill-from", type=date.fromisoformat)
    parser.add_argument("--backfill-to", type=date.fromisoformat)
    parser.add_argument("--serve", action="store_true", help='serve the Monday 05:00 UTC schedule ("0 5 * * 1")')
    parser.add_argument("--no-prefect", action="store_true",
                        help="run without importing Prefect (cron on the VPS); read at import time, see NO_PREFECT")
    args = parser.parse_args(argv)
    if args.serve and NO_PREFECT:
        parser.error("--serve needs Prefect: drop --no-prefect / PIPELINE_NO_PREFECT")

    if args.serve:
        weekly_office_program_performance_flow.serve(name="scheduled", cron="0 5 * * 1",
                                                     parameters={"trigger": "scheduled"})
        return 0
    try:
        if args.backfill_from or args.backfill_to:
            if not (args.backfill_from and args.backfill_to):
                parser.error("--backfill-from and --backfill-to go together")
            result = backfill_weekly_office_program_performance(args.backfill_from, args.backfill_to)
        else:
            result = weekly_office_program_performance_flow(
                week_start=args.week_start, lookback_weeks=args.lookback_weeks, trigger=args.trigger,
                requested_by=args.requested_by, run_id=args.run_id)
    except store.RunAlreadyRunning as exc:
        print(json.dumps({"status": "already_running", "run_id": exc.run_id}))
        return 2
    except Exception as exc:  # the run row already says failed (fail_run); the CLI reports and exits 1
        print(json.dumps({"status": "failed", "error": store.sanitize_error(f"{exc.__class__.__name__}: {exc}")}))
        return 1
    print(json.dumps(result, default=str, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
