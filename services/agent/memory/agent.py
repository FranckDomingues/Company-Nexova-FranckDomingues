"""AgentMemory: what the graph needs from the memory flow, bundled so build_graph() takes one optional argument.

    store     MemoryStore (SQLite): recall / propose / resolve
    generate  (question, context, memories) -> GeneratedTurn — answer + propuesta_memoria in ONE structured call
    classify  (proposal_text, message) -> ReplyLabel — the user's reply to a pending proposal

from_rag() wires the real model calls (data/pipelines/rag.py client, GENERATION_MODEL, the embedding model for
similarity); tests pass stubs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Callable

from .llm import GeneratedTurn, ReplyLabel, classify_reply, generate_with_memory
from .store import MemoryStore

Generate = Callable[[str, list[dict[str, Any]], list[dict[str, Any]]], GeneratedTurn]
Classify = Callable[[str, str], ReplyLabel]


@dataclass
class AgentMemory:
    store: MemoryStore
    generate: Generate
    classify: Classify

    @classmethod
    def from_rag(cls, rag, path: str | None = None) -> "AgentMemory":
        store = MemoryStore(path or os.environ.get("AGENT_MEMORY_DB") or None, embedder=rag.process.embed)
        return cls(store=store,
                   generate=lambda question, context, memories: generate_with_memory(rag, question, context, memories),
                   classify=lambda proposal_text, message: classify_reply(rag, proposal_text, message))
