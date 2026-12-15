"""Agent memory (task 24, Hito 8 Parte 1): what Nexova's support assistant may remember between conversations.

store.py   — MemoryStore: persistent SQLite store (memories, proposals, append-only audit log), never Qdrant's
             `nexova_knowledge` (the RAG stays read-only).
policy.py  — what is memorable and what must never be stored (Hito 8 BRIEFING), checked in code.
llm.py     — the single structured generation call (answer + propuesta_memoria) and the reply-intent classifier.
"""
