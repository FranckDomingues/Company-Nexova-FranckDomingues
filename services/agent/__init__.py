"""Nexova support agent (tasks 21–22, LangGraph; memory in task 24 — memory/, docs/agent/memory-design.md): the RAG of data/pipelines/rag.py and the incident tool as an
explicit graph.

    receive_question ─(rejected)──────────────────────────────────────────► END
          │ (valid)
    plan_sources ─(knowledge)──────────────► retrieve ─(no_context)─► no_context ─┐
          │ (incidents)                        ▲  │ (has_context)                 │
    incident_lookup ─(knowledge: mixed question)┘  └─► generate ────────────────►├─► respond ─► END
          └─(respond: ticket-only question) ─────────────────────────────────────┘

With an AgentMemory (task 24) the graph adds resolve_pending (after receive_question), recall_memory (after retrieve)
and propose_memory (after generate); without one it is exactly the graph above.

services/ is not an installed package: the API loads this package by file path (services/api/app/main.py), so
modules here import each other relatively. retrieve() and generate_answer() come from data/pipelines/rag.py
(pipeline.py loads that module once); the incident tool reads tickets only through the company-tools MCP server.
"""

from .graph import AgentGraphError, build_graph, compile_agent_graph
from .runner import Agent, AgentRun
from .state import AgentState
from .tracing import JsonlTracer

__all__ = ["Agent", "AgentGraphError", "AgentRun", "AgentState", "JsonlTracer", "build_graph", "compile_agent_graph"]
