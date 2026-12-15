"""Nexova support agent (task 21, LangGraph — Parte 1): the RAG flow of data/pipelines/rag.py as an explicit graph.

    receive_question ──(invalid)──────────────────────────────► END
           │ (valid)
           ▼
       retrieve ──(no chunk ≥ min_score)──► no_context ──────► END
           │ (context)
           ▼
       generate ────────────────────────────────────────────► END

services/ is not an installed package: the API loads this package by file path (services/api/app/main.py), so
modules here import each other relatively. retrieve() and generate_answer() come from data/pipelines/rag.py
(pipeline.py loads that module once); nothing of the RAG is re-implemented here.
"""

from .graph import AgentGraphError, build_graph, compile_agent_graph
from .runner import Agent, AgentRun
from .state import AgentState
from .tracing import JsonlTracer

__all__ = ["Agent", "AgentGraphError", "AgentRun", "AgentState", "JsonlTracer", "build_graph", "compile_agent_graph"]
