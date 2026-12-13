"""Each subflow called on its own (not through the main flow), against the local PostgreSQL."""
import importlib.util, json, sys
from datetime import date
from pathlib import Path
repo = Path.cwd()
spec = importlib.util.spec_from_file_location("pipeline", repo / "data/pipelines/pipeline.py")
p = importlib.util.module_from_spec(spec); sys.modules["pipeline"] = p; spec.loader.exec_module(p)
ws, we = date(2026, 11, 30), date(2026, 12, 14)
ext = p.extract_weekly_performance_sources(ws, we)
print("## extract_weekly_performance_sources(2026-11-30, 2026-12-14)")
print(json.dumps({"raw_rows": len(ext["raw"]), "event_types": ext["raw"]["event_type"].value_counts().to_dict(),
                  "domain_orders": ext["domain_orders"], "domain_error": ext["domain_error"]}, indent=1, default=str))
tr = p.transform_weekly_office_program_kpis(ext["raw"], ws, we)
print("## transform_weekly_office_program_kpis(raw, …)")
print(json.dumps({"rows": tr["rows"], "events_deduplicated": tr["stats"].events_deduplicated,
                  "events_rejected": tr["stats"].events_rejected}, indent=1, default=str))
ld = p.load_weekly_office_program_performance(tr["rows"], ws, we)
print("## load_weekly_office_program_performance(rows, …)  (no run log: the subflow only loads)")
print(json.dumps(ld))
