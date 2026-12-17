"""Record the agent eval traces (tasks 21–22): run every case of data/eval/agent/cases.json once through the compiled
graph and write its trace to data/eval/agent/traces.jsonl (replaced on each run) plus the case → trace_id map
in data/eval/agent/runs.json. The evals in tests/pipelines/test_agent_evals.py then read only these files.

Needs the live stack: Qdrant with nexova_knowledge, the 4Geeks models (services/api/.env) and, since task 23, the
company-tools MCP server (MCP_SERVER_URL) with its OAuth issuer (OAUTH_ISSUER, AGENT_OAUTH_CLIENT_SECRET), in front of
the API's Incident Manager. Cases with "incident_manager": "down" / "slow" use --down-url (no MCP server listening) /
--slow-url (a server that answers after the tool's timeout) to record the fallback path.

    docker compose --profile mcp up -d qdrant keycloak mcp-company-tools
    services/api/.venv/bin/python scripts/record_agent_traces.py --slow-url http://127.0.0.1:8099/mcp
"""

from __future__ import annotations

import argparse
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--down-url", default="http://127.0.0.1:9/mcp")
    parser.add_argument("--slow-url", default="http://127.0.0.1:8099/mcp")
    args = parser.parse_args()
    agent_pkg = load_agent_package()
    rag = agent_pkg.pipeline.rag_pipeline()
    rag.process.load_env()                                   # LLM_* and model IDs from services/api/.env
    traces = EVAL_DIR / "traces.jsonl"
    traces.unlink(missing_ok=True)
    tracer = agent_pkg.JsonlTracer(traces)
    from nexova_agent.tools.incidents import McpIncidentsTool

    agents = {"live": agent_pkg.Agent(tracer=tracer),
              "down": agent_pkg.Agent(tracer=tracer, incidents_tool=McpIncidentsTool(server_url=args.down_url)),
              "slow": agent_pkg.Agent(tracer=tracer, incidents_tool=McpIncidentsTool(server_url=args.slow_url))}
    cases = json.loads((EVAL_DIR / "cases.json").read_text(encoding="utf-8"))["cases"]
    runs = {}
    for case in cases:
        run = agents[case.get("incident_manager", "live")].run(case["question"])
        runs[case["id"]] = run.trace_id
        print(f"{case['id']:<34} {run.outcome:<16} {'+'.join(run.sources) or '-':<22} {' → '.join(run.nodes)}")
    (EVAL_DIR / "runs.json").write_text(json.dumps(runs, indent=2) + "\n", encoding="utf-8")
    print(f"{len(runs)} runs → {traces.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
