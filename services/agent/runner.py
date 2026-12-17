"""Agent: the compiled graph + tracer + checkpointer, built once. run() is what the endpoint calls."""

from __future__ import annotations

import os
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.memory import MemorySaver

from .harness import SupportHarness, UnsafeMemoryReply, security_violation
from .support import SupportScope, support_pipeline
from .graph import build_graph, compile_agent_graph
from .memory.agent import AgentMemory
from .nodes import GenerateAnswer, Retrieve
from .pipeline import rag_pipeline
from .tools.incidents import McpIncidentsTool
from .tracing import NODE_SOURCES, JsonlTracer


def sources_of(executed: list[str]) -> list[str]:
    return [NODE_SOURCES[node] for node in executed if node in NODE_SOURCES]


@dataclass(frozen=True)
class AgentRun:
    trace_id: str
    answer: str
    outcome: str
    nodes: list[str]
    sources: list[str]              # sources actually used, in order: "incident_lookup" (tool), "rag", "memory"
    conversation_id: str | None = None
    memory: dict[str, Any] | None = None   # {"decision": ..., "proposal": ..., "recalled": [ids]} when memory is on


class AgentRunFailed(RuntimeError):
    """A node raised; the cause is in the trace and the server log, never in the HTTP response."""

    def __init__(self, trace_id: str, node: str | None):
        super().__init__(f"agent run {trace_id} failed in node {node}")
        self.trace_id = trace_id
        self.node = node


class Agent:
    def __init__(self, *, retrieve: Retrieve | None = None, generate_answer: GenerateAnswer | None = None,
                 no_context_answer: str | None = None, tracer: JsonlTracer | None = None,
                 checkpointer: MemorySaver | None = None, incidents_tool: McpIncidentsTool | None = None,
                 memory: AgentMemory | None = None, max_threads: int = 200, harness: SupportHarness | bool | None = None):
        self.harness = SupportHarness() if harness is None else harness
        if retrieve is None or generate_answer is None or no_context_answer is None:
            rag = support_pipeline(rag_pipeline()) if self.harness else rag_pipeline()
            retrieve = retrieve or rag.retrieve
            generate_answer = generate_answer or rag.generate_answer
            no_context_answer = no_context_answer or rag.NO_CONTEXT_ANSWER
        self.tracer = tracer or JsonlTracer()
        if self.harness:
            self.tracer.private = True
        self.checkpointer = checkpointer or MemorySaver()
        self.incidents_tool = incidents_tool or McpIncidentsTool()
        if memory is not None and self.harness:
            original_classify = memory.classify
            def classify(proposal, message):
                if security_violation(proposal):
                    raise UnsafeMemoryReply()
                label = original_classify(proposal, message)
                if security_violation(label.texto_editado or "") or security_violation(label.resto):
                    raise UnsafeMemoryReply()
                return label
            memory = AgentMemory(memory.store, memory.generate, classify)
        self.memory = memory
        wrap = (lambda name, fn: self.harness.wrap(name, fn, self.tracer)) if self.harness else self.tracer.wrap
        self.graph = compile_agent_graph(
            build_graph(retrieve, generate_answer, no_context_answer, self.incidents_tool, wrap=wrap, memory=memory),
            self.checkpointer)
        self._threads: deque[str] = deque()
        self._max_threads = max_threads

    def run(self, question: str, *, conversation_id: str | None = None, actor: str | None = None) -> AgentRun:
        """One turn. With memory, conversation_id groups turns (a new one is created if missing)."""
        trace_id = uuid.uuid4().hex
        config = {"configurable": {"thread_id": trace_id}}
        initial: dict[str, Any] = {"question": question}
        if self.harness:
            initial.update(actor=actor, trace_id=trace_id)
        if self.memory is not None:
            conversation_id = conversation_id or uuid.uuid4().hex
            initial.update(trace_id=trace_id, conversation_id=conversation_id, actor=actor)
        else:
            conversation_id = None
        extra = {"conversation_id": conversation_id} if self.memory is not None else {}
        self.tracer.write(trace_id, "run_started", question=question, **extra)
        started = time.perf_counter()
        try:
            final = self.graph.invoke(initial, config)
        except Exception as exc:
            executed = self.tracer.executed_nodes(trace_id, forget=True)
            node = executed[-1] if executed else None
            self.tracer.write(trace_id, "run_failed", nodes=executed, sources=sources_of(executed), failed_node=node,
                              error=f"{type(exc).__name__}: {str(exc)[:300]}",
                              duration_ms=round((time.perf_counter() - started) * 1000, 1))
            self._remember(trace_id)
            raise AgentRunFailed(trace_id, node) from exc
        executed = self.tracer.executed_nodes(trace_id, forget=True)
        sources = sources_of(executed) + (["memory"] if final.get("memories") else [])
        memory = None
        if self.memory is not None:
            memory = {"decision": final.get("memory_decision"), "proposal": final.get("memory_proposal"),
                      "recalled": [m["id"] for m in final.get("memories") or []]}
        self.tracer.write(trace_id, "run_finished", nodes=executed, sources=sources, outcome=final.get("outcome"),
                          answer=final.get("answer"), **extra, **({"memory": memory} if memory is not None else {}),
                          duration_ms=round((time.perf_counter() - started) * 1000, 1))
        self._remember(trace_id)
        return AgentRun(trace_id, final.get("answer", ""), final.get("outcome", ""), executed, sources,
                        conversation_id, memory)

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


def build_agent(scope: SupportScope | None = None) -> Agent:
    """The HTTP agent always has the harness. Unknown accounts get no tools, RAG or memory."""
    import hashlib
    from pathlib import Path
    scope = scope or SupportScope()
    rag = support_pipeline(rag_pipeline())
    memory = None
    if scope.account and os.environ.get("AGENT_MEMORY", "on").strip().lower() not in ("0", "off", "false", "no"):
        # Do not import legacy shared memories into an account. Stable hashed paths
        # prevent path traversal and preserve isolation even with arbitrary account names.
        base = Path(os.environ.get("AGENT_SUPPORT_MEMORY_DIR") or Path(__file__).parent / ".memory" / "support")
        path = base / (hashlib.sha256(scope.account.encode()).hexdigest() + ".sqlite3")
        memory = AgentMemory.from_rag(rag, str(path))
    return Agent(retrieve=rag.retrieve, generate_answer=rag.generate_answer, no_context_answer=rag.NO_CONTEXT_ANSWER,
                 memory=memory, harness=SupportHarness(scope), tracer=JsonlTracer(
                     Path(os.environ.get("AGENT_SUPPORT_TRACE_DIR") or Path(__file__).parent / ".traces" / "support") /
                     (hashlib.sha256(scope.account.encode()).hexdigest() + ".jsonl"), private=True))
