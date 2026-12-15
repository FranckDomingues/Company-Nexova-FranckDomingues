"""Record the agent eval traces (task 21): run every case of data/eval/agent/cases.json once through the compiled
graph and write its trace to data/eval/agent/traces.jsonl (replaced on each run) plus the case → trace_id map
in data/eval/agent/runs.json. Needs the live stack (Qdrant with nexova_knowledge + the 4Geeks models in
services/api/.env); the evals in tests/pipelines/test_agent_evals.py then read only these files.

    docker compose up -d qdrant
    services/api/.venv/bin/python scripts/record_agent_traces.py
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
EVAL_DIR = REPO / "data" / "eval" / "agent"


def load_agent_package():
    init = REPO / "services" / "agent" / "__init__.py"
    spec = importlib.util.spec_from_file_location("nexova_agent", init, submodule_search_locations=[str(init.parent)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    agent_pkg = load_agent_package()
    rag = agent_pkg.pipeline.rag_pipeline()
    rag.process.load_env()                                   # LLM_* and model IDs from services/api/.env
    traces = EVAL_DIR / "traces.jsonl"
    traces.unlink(missing_ok=True)
    agent = agent_pkg.Agent(tracer=agent_pkg.JsonlTracer(traces))
    cases = json.loads((EVAL_DIR / "cases.json").read_text(encoding="utf-8"))["cases"]
    runs = {}
    for case in cases:
        run = agent.run(case["question"])
        runs[case["id"]] = run.trace_id
        print(f"{case['id']:<26} {run.outcome:<16} {' → '.join(run.nodes)}")
    (EVAL_DIR / "runs.json").write_text(json.dumps(runs, indent=2) + "\n", encoding="utf-8")
    print(f"{len(runs)} runs → {traces.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
