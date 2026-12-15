"""Builds and compiles the agent graph. Compilation happens once (Agent at API start-up), never per request.

LangGraph's compile() already rejects an edge to an unknown node and a graph without an entry point, but it
accepts an orphan node or a node with no way to END. compile_agent_graph() adds those structural checks so a
broken graph fails at build time with a clear AgentGraphError instead of misbehaving in production.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from . import nodes
from .memory.agent import AgentMemory
from .state import AgentState
from .tools.incidents import McpIncidentsTool

NodeWrapper = Callable[[str, Callable], Callable]


class AgentGraphError(RuntimeError):
    """Structural problem found while compiling the agent graph."""


def build_graph(retrieve: nodes.Retrieve, generate_answer: nodes.GenerateAnswer, no_context_answer: str,
                incidents_tool: McpIncidentsTool, wrap: NodeWrapper = lambda name, fn: fn,
                memory: AgentMemory | None = None) -> StateGraph:
    """Nodes and edges. Every edge after the entry is chosen by an explicit exit condition (nodes.after_*).

    memory=None: the task 21–22 graph, unchanged. With an AgentMemory (task 24) three nodes are added —
    resolve_pending after receive_question, recall_memory after retrieve, propose_memory after generate — and
    generate becomes the single structured call that also returns propuesta_memoria.
    """
    builder = StateGraph(AgentState)
    builder.add_node("receive_question", wrap("receive_question", nodes.receive_question))
    builder.add_node("plan_sources", wrap("plan_sources", nodes.plan_sources))
    builder.add_node("incident_lookup", wrap("incident_lookup", nodes.make_incident_node(incidents_tool)))
    builder.add_node("retrieve", wrap("retrieve", nodes.make_retrieve_node(retrieve)))
    builder.add_node("no_context", wrap("no_context", nodes.make_no_context_node(no_context_answer)))
    builder.add_node("respond", wrap("respond", nodes.respond))

    builder.add_edge(START, "receive_question")
    builder.add_conditional_edges("plan_sources", nodes.after_plan, {"incidents": "incident_lookup", "knowledge": "retrieve"})
    builder.add_conditional_edges("incident_lookup", nodes.after_incidents, {"knowledge": "retrieve", "respond": "respond"})
    builder.add_edge("no_context", "respond")
    builder.add_edge("respond", END)

    if memory is None:
        builder.add_node("generate", wrap("generate", nodes.make_generate_node(generate_answer)))
        builder.add_conditional_edges("receive_question", nodes.after_receive, {"valid": "plan_sources", "rejected": END})
        builder.add_conditional_edges("retrieve", nodes.after_retrieve, {"has_context": "generate", "no_context": "no_context"})
        builder.add_edge("generate", "respond")
        return builder

    builder.add_node("resolve_pending", wrap("resolve_pending", nodes.make_resolve_pending_node(memory)))
    builder.add_node("recall_memory", wrap("recall_memory", nodes.make_recall_node(memory)))
    builder.add_node("generate", wrap("generate", nodes.make_memory_generate_node(memory)))
    builder.add_node("propose_memory", wrap("propose_memory", nodes.make_propose_node(memory)))
    builder.add_conditional_edges("receive_question", nodes.after_receive, {"valid": "resolve_pending", "rejected": END})
    builder.add_conditional_edges("resolve_pending", nodes.after_resolve, {"continue": "plan_sources", "done": "respond"})
    builder.add_edge("retrieve", "recall_memory")
    builder.add_conditional_edges("recall_memory", nodes.after_recall, {"generate": "generate", "no_context": "no_context"})
    builder.add_conditional_edges("generate", nodes.after_generate, {"propose": "propose_memory", "respond": "respond"})
    builder.add_edge("propose_memory", "respond")
    return builder


def compile_agent_graph(builder: StateGraph, checkpointer: BaseCheckpointSaver | None = None) -> Any:
    """compile() + reachability checks: every node reachable from START and able to reach END."""
    try:
        compiled = builder.compile(checkpointer=checkpointer if checkpointer is not None else MemorySaver())
    except ValueError as exc:
        raise AgentGraphError(f"agent graph does not compile: {exc}") from exc
    drawn = compiled.get_graph()
    forward: dict[str, set[str]] = defaultdict(set)
    backward: dict[str, set[str]] = defaultdict(set)
    for edge in drawn.edges:
        forward[edge.source].add(edge.target)
        backward[edge.target].add(edge.source)

    def reach(start: str, links: dict[str, set[str]]) -> set[str]:
        seen, todo = {start}, [start]
        while todo:
            for nxt in links[todo.pop()] - seen:
                seen.add(nxt)
                todo.append(nxt)
        return seen

    names = set(drawn.nodes) - {START, END}
    unreachable = sorted(names - reach(START, forward))
    if unreachable:
        raise AgentGraphError(f"agent graph: node(s) not reachable from START: {', '.join(unreachable)}")
    dead_ends = sorted(names - reach(END, backward))
    if dead_ends:
        raise AgentGraphError(f"agent graph: node(s) with no path to END: {', '.join(dead_ends)}")
    return compiled
