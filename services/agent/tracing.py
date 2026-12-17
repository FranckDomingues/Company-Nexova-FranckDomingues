"""Structured trace of every agent run: one JSON object per line (JSONL), queryable after the run by trace_id.

No LangSmith account (AUTOPILOT rule 11): the trace is a local file. Events of one run, in order:
    run_started → node (one per executed node: order, source, input, output, duration) → run_finished | run_failed
run_finished/run_failed carry `sources`: the data sources used, in order ("incident_lookup" tool, "rag").
The trace_id is also the LangGraph thread_id, so the trace and the checkpoints of a run share one key.
Chunks are logged as references (source_document, section, chunk_index, score), not their text.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from langchain_core.runnables import RunnableConfig

from .state import STATE_KEYS

# Nodes that read a data source: the trace marks them so a run shows whether it used the RAG, a tool, or both.
NODE_SOURCES = {"incident_lookup": "incident_lookup", "retrieve": "rag"}

DEFAULT_TRACE_PATH = Path(__file__).resolve().parent / ".traces" / "agent-traces.jsonl"


class AgentStateError(RuntimeError):
    """A node returned a key that is not part of AgentState (LangGraph would silently drop it)."""


def default_trace_path() -> Path:
    return Path(os.environ.get("AGENT_TRACE_PATH") or DEFAULT_TRACE_PATH)


def summarize(values: dict[str, Any]) -> dict[str, Any]:
    out = dict(values)
    if "context" in out:
        out["context"] = [{"source_document": c.get("source_document"), "section": c.get("section"),
                           "chunk_index": c.get("chunk_index"),
                           "score": round(float(c["score"]), 4) if c.get("score") is not None else None}
                          for c in out["context"]]
    return out


class JsonlTracer:
    def __init__(self, path: str | os.PathLike | None = None, *, private: bool = False):
        self.private = private
        self.path = Path(path) if path else default_trace_path()
        self._lock = threading.Lock()
        self._nodes: dict[str, list[str]] = {}

    # -------------------------------------------------------- writing
    def write(self, trace_id: str, event: str, **fields: Any) -> None:
        if self.private:
            # Preserve observability without retaining customer content, secrets or model output.
            allowed = {"node", "order", "source", "status", "duration_ms", "nodes", "sources", "outcome",
                       "failed_node", "guardrail", "failure_type", "action"}
            fields = {key: value for key, value in fields.items() if key in allowed}
        record = {"trace_id": trace_id, "event": event,
                  "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), **fields}
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def wrap(self, name: str, fn: Callable[[dict], dict], *, with_config: bool = False) -> Callable:
        """Instrument a node: record order, input, output and duration; record the failure and re-raise."""
        def traced(state: dict, config: RunnableConfig) -> dict:
            trace_id = config["configurable"]["thread_id"]
            with self._lock:
                executed = self._nodes.setdefault(trace_id, [])
                executed.append(name)
                order = len(executed)
            started = time.perf_counter()
            try:
                update = (fn(state, config) if with_config else fn(state)) or {}
                unknown = sorted(set(update) - STATE_KEYS)
                if unknown:
                    raise AgentStateError(f"node {name!r} returned keys outside AgentState: {unknown}")
            except Exception as exc:
                self.write(trace_id, "node", node=name, order=order, source=NODE_SOURCES.get(name), status="error",
                           duration_ms=round((time.perf_counter() - started) * 1000, 1),
                           input=summarize(state), error=f"{type(exc).__name__}: {str(exc)[:300]}")
                raise
            self.write(trace_id, "node", node=name, order=order, source=NODE_SOURCES.get(name), status="ok",
                       duration_ms=round((time.perf_counter() - started) * 1000, 1),
                       input=summarize(state), output=summarize(update))
            return update
        traced.__name__ = name
        return traced

    def executed_nodes(self, trace_id: str, *, forget: bool = False) -> list[str]:
        with self._lock:
            return list(self._nodes.pop(trace_id, []) if forget else self._nodes.get(trace_id, []))

    # -------------------------------------------------------- reading
    def read(self, trace_id: str) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        events = []
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                if trace_id in line:
                    record = json.loads(line)
                    if record.get("trace_id") == trace_id:
                        events.append(record)
        return events
