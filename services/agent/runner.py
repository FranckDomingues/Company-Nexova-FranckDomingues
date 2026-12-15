"""Agent: the compiled graph + tracer + checkpointer, built once. run() is what the endpoint calls."""

from __future__ import annotations

import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.memory import MemorySaver

from .graph import build_graph, compile_agent_graph
from .nodes import GenerateAnswer, Retrieve
from .pipeline import rag_pipeline
from .tools.incidents import IncidentsTool
from .tracing import NODE_SOURCES, JsonlTracer


def sources_of(executed: list[str]) -> list[str]:
    return [NODE_SOURCES[node] for node in executed if node in NODE_SOURCES]


@dataclass(frozen=True)
class AgentRun:
    trace_id: str
    answer: str
    outcome: str
    nodes: list[str]
    sources: list[str]              # sources actually used, in order: "incident_lookup" (tool) and/or "rag"


class AgentRunFailed(RuntimeError):
    """A node raised; the cause is in the trace and the server log, never in the HTTP response."""

    def __init__(self, trace_id: str, node: str | None):
        super().__init__(f"agent run {trace_id} failed in node {node}")
        self.trace_id = trace_id
        self.node = node


class Agent:
    def __init__(self, *, retrieve: Retrieve | None = None, generate_answer: GenerateAnswer | None = None,
                 no_context_answer: str | None = None, tracer: JsonlTracer | None = None,
                 checkpointer: MemorySaver | None = None, incidents_tool: IncidentsTool | None = None,
                 max_threads: int = 200):
        if retrieve is None or generate_answer is None or no_context_answer is None:
            rag = rag_pipeline()                        # data/pipelines/rag.py — reused, not rewritten
            retrieve = retrieve or rag.retrieve
            generate_answer = generate_answer or rag.generate_answer
            no_context_answer = no_context_answer or rag.NO_CONTEXT_ANSWER
        self.tracer = tracer or JsonlTracer()
        self.checkpointer = checkpointer or MemorySaver()
        self.incidents_tool = incidents_tool or IncidentsTool()
        self.graph = compile_agent_graph(
            build_graph(retrieve, generate_answer, no_context_answer, self.incidents_tool, wrap=self.tracer.wrap),
            self.checkpointer)
        self._threads: deque[str] = deque()
        self._max_threads = max_threads

    def run(self, question: str) -> AgentRun:
        trace_id = uuid.uuid4().hex
        config = {"configurable": {"thread_id": trace_id}}
        self.tracer.write(trace_id, "run_started", question=question)
        started = time.perf_counter()
        try:
            final = self.graph.invoke({"question": question}, config)
        except Exception as exc:
            executed = self.tracer.executed_nodes(trace_id, forget=True)
            node = executed[-1] if executed else None
            self.tracer.write(trace_id, "run_failed", nodes=executed, sources=sources_of(executed), failed_node=node,
                              error=f"{type(exc).__name__}: {str(exc)[:300]}",
                              duration_ms=round((time.perf_counter() - started) * 1000, 1))
            self._remember(trace_id)
            raise AgentRunFailed(trace_id, node) from exc
        executed = self.tracer.executed_nodes(trace_id, forget=True)
        self.tracer.write(trace_id, "run_finished", nodes=executed, sources=sources_of(executed), outcome=final.get("outcome"),
                          answer=final.get("answer"), duration_ms=round((time.perf_counter() - started) * 1000, 1))
        self._remember(trace_id)
        return AgentRun(trace_id, final.get("answer", ""), final.get("outcome", ""), executed, sources_of(executed))

    def checkpoints(self, trace_id: str) -> list[dict[str, Any]]:
        """Checkpoint history of a run (newest first): one per state transition, from the checkpointer."""
        config = {"configurable": {"thread_id": trace_id}}
        return [{"checkpoint_id": snap.config["configurable"]["checkpoint_id"],
                 "step": snap.metadata.get("step"), "source": snap.metadata.get("source"),
                 "next": list(snap.next), "state_keys": sorted(snap.values)}
                for snap in self.graph.get_state_history(config)]

    def trace(self, trace_id: str) -> list[dict[str, Any]]:
        return self.tracer.read(trace_id)

    def _remember(self, trace_id: str) -> None:
        """MemorySaver lives in RAM: keep the checkpoints of the last max_threads runs only."""
        self._threads.append(trace_id)
        while len(self._threads) > self._max_threads:
            self.checkpointer.delete_thread(self._threads.popleft())
