"""MemoryStore: the agent's persistent memory — SQLite, separate from the RAG (Qdrant `nexova_knowledge` is never
written). Explicit interface: recall() reads, propose() / resolve() are the only way to write, consolidate() cleans.

Tables
  memories   approved facts (text, category, business_line, embedding) with status active | superseded | archived
  proposals  what the agent proposed in a conversation; at most ONE `pending` per conversation (unique partial index)
  audit      append-only log (triggers forbid UPDATE/DELETE): every proposal, decision, write, block, expiry and
             consolidation, with the user message, the classified label, its confidence, the actor and a timestamp

Expiration / consolidation policy (rag-free, documented in docs/agent/memory-design.md)
  - a pending proposal lives PENDING_TTL_MINUTES; after that, or when the user changes topic or answers ambiguously,
    it is discarded — never approved by silence;
  - similarity never decides a write on its own (calibrated on the embedding model, docs/agent/memory-design.md:
    rewordings of a fact score 0.83–0.91, corrections 0.80–0.90 and a narrower scope 0.92 — indistinguishable):
      · a proposal almost identical to an active memory (cosine ≥ DUPLICATE_SIMILARITY) is not asked again;
      · a proposal similar to an active memory of the same category and business line (≥ SUPERSEDE_SIMILARITY)
        says so: "sustituiría a «…»" — the user's approval covers the replacement, and only then the old memory
        becomes `superseded` (kept for the audit trail). An approved write is never silently dropped;
  - at most MAX_ACTIVE_PER_LINE active memories per business line: the least recently used are archived;
  - memories not recalled for UNUSED_DAYS are archived.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from .policy import BUSINESS_LINES, CATEGORIES, check_forbidden

DEFAULT_DB = Path(__file__).resolve().parents[1] / ".memory" / "agent-memory.sqlite3"
PENDING_TTL_MINUTES = 30
DUPLICATE_SIMILARITY = 0.97
SUPERSEDE_SIMILARITY = 0.75
RECALL_MIN_SIMILARITY = 0.45
RECALL_K = 3
MAX_ACTIVE_PER_LINE = 50
UNUSED_DAYS = 180

Embedder = Callable[[str], list[float]]

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
  id TEXT PRIMARY KEY, text TEXT NOT NULL, category TEXT NOT NULL, business_line TEXT NOT NULL,
  embedding TEXT, status TEXT NOT NULL DEFAULT 'active', approved_by TEXT, source_proposal_id TEXT,
  created_at TEXT NOT NULL, last_used_at TEXT, use_count INTEGER NOT NULL DEFAULT 0, superseded_by TEXT);
CREATE TABLE IF NOT EXISTS proposals (
  id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, text TEXT NOT NULL, category TEXT NOT NULL,
  business_line TEXT NOT NULL, reason TEXT, status TEXT NOT NULL, origin_message TEXT, origin_trace_id TEXT,
  proposed_by_actor TEXT, created_at TEXT NOT NULL, resolved_at TEXT, replaces_memory_id TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_per_conversation ON proposals(conversation_id) WHERE status = 'pending';
CREATE TABLE IF NOT EXISTS audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, event TEXT NOT NULL, conversation_id TEXT,
  proposal_id TEXT, memory_id TEXT, actor TEXT, user_message TEXT, label TEXT, confidence REAL, detail TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"\w+", text.lower()) if len(t) > 3}


class MemoryStore:
    def __init__(self, path: str | Path | None = None, embedder: Embedder | None = None,
                 clock: Callable[[], datetime] = _now):
        self.path = Path(path) if path else DEFAULT_DB
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.embedder = embedder
        self.clock = clock
        self._lock = threading.Lock()
        with self._connect() as db:
            db.executescript(SCHEMA)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(proposals)")}
            if "replaces_memory_id" not in columns:          # store created before the column existed
                db.execute("ALTER TABLE proposals ADD COLUMN replaces_memory_id TEXT")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """One transaction: committed if the block succeeds, rolled back if it raises; the connection is closed."""
        db = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    # ------------------------------------------------------------ similarity
    def _vector(self, text: str) -> list[float] | None:
        return self.embedder(text) if self.embedder else None

    def _similarity(self, text: str, vector: list[float] | None, row: sqlite3.Row) -> float:
        if vector is not None and row["embedding"]:
            return _cosine(vector, json.loads(row["embedding"]))
        a, b = _tokens(text), _tokens(row["text"])          # no embedder (tests, degraded mode): word overlap
        return len(a & b) / len(a | b) if a | b else 0.0

    # ------------------------------------------------------------ audit
    def _audit(self, db: sqlite3.Connection, event: str, **fields: Any) -> None:
        detail = fields.pop("detail", None)
        db.execute("INSERT INTO audit (ts, event, conversation_id, proposal_id, memory_id, actor, user_message, label, confidence, detail)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (_iso(self.clock()), event, fields.get("conversation_id"), fields.get("proposal_id"), fields.get("memory_id"),
                    fields.get("actor"), fields.get("user_message"), fields.get("label"), fields.get("confidence"),
                    json.dumps(detail, ensure_ascii=False) if detail is not None else None))

    def audit_log(self, conversation_id: str | None = None) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM audit" + (" WHERE conversation_id = ?" if conversation_id else "") + " ORDER BY seq",
                              (conversation_id,) if conversation_id else ()).fetchall()
        return [{**dict(r), "detail": json.loads(r["detail"]) if r["detail"] else None} for r in rows]

    # ------------------------------------------------------------ read
    def recall(self, query: str, k: int = RECALL_K, min_similarity: float = RECALL_MIN_SIMILARITY) -> list[dict[str, Any]]:
        """The approved memories relevant to `query` (best first). Recalling one refreshes its last use."""
        vector = self._vector(query)
        with self._lock, self._connect() as db:
            rows = db.execute("SELECT * FROM memories WHERE status = 'active'").fetchall()
            scored = sorted(((self._similarity(query, vector, r), r) for r in rows), key=lambda x: x[0], reverse=True)
            hits = [(s, r) for s, r in scored if s >= min_similarity][:k]
            now = _iso(self.clock())
            for _, r in hits:
                db.execute("UPDATE memories SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?", (now, r["id"]))
        return [{"id": r["id"], "text": r["text"], "category": r["category"], "business_line": r["business_line"],
                 "similarity": round(s, 4), "approved_by": r["approved_by"], "created_at": r["created_at"]} for s, r in hits]

    def active_memories(self) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT id, text, category, business_line, approved_by, created_at, last_used_at, use_count"
                              " FROM memories WHERE status = 'active' ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def pending(self, conversation_id: str) -> dict[str, Any] | None:
        """The pending proposal of a conversation; one older than PENDING_TTL_MINUTES is expired (discarded) first."""
        with self._lock, self._connect() as db:
            row = db.execute("SELECT * FROM proposals WHERE conversation_id = ? AND status = 'pending'", (conversation_id,)).fetchone()
            if row is None:
                return None
            if datetime.fromisoformat(row["created_at"]) < self.clock() - timedelta(minutes=PENDING_TTL_MINUTES):
                db.execute("UPDATE proposals SET status = 'expired', resolved_at = ? WHERE id = ?", (_iso(self.clock()), row["id"]))
                self._audit(db, "proposal_expired", conversation_id=conversation_id, proposal_id=row["id"],
                            detail={"ttl_minutes": PENDING_TTL_MINUTES})
                return None
            return dict(row)

    # ------------------------------------------------------------ write path 1: propose (never writes a memory)
    def propose(self, conversation_id: str, text: str, category: str, business_line: str, reason: str, *,
                origin_message: str, actor: str | None = None, trace_id: str | None = None) -> dict[str, Any]:
        """Register a proposal as pending. Returns {"status": "pending"|"blocked"|"suppressed", ...}."""
        with self._lock, self._connect() as db:
            proposal_id = uuid.uuid4().hex
            if category not in CATEGORIES or business_line not in BUSINESS_LINES:
                self._audit(db, "proposal_blocked", conversation_id=conversation_id, actor=actor, user_message=origin_message,
                            detail={"text": text, "reason": "unknown_category_or_business_line", "category": category,
                                    "business_line": business_line, "trace_id": trace_id})
                return {"status": "blocked", "reason": "unknown_category_or_business_line"}
            forbidden = check_forbidden(text)
            if forbidden:
                self._audit(db, "proposal_blocked", conversation_id=conversation_id, actor=actor, user_message=origin_message,
                            detail={"text": text, "reason": forbidden, "trace_id": trace_id})
                return {"status": "blocked", "reason": forbidden}
            vector = self._vector(text)
            replaces, replaces_similarity = None, 0.0
            for row in db.execute("SELECT * FROM memories WHERE status = 'active'").fetchall():
                similarity = self._similarity(text, vector, row)
                if similarity >= DUPLICATE_SIMILARITY:        # already remembered: do not ask the user again
                    self._audit(db, "proposal_suppressed", conversation_id=conversation_id, actor=actor, memory_id=row["id"],
                                user_message=origin_message, detail={"text": text, "reason": "already_remembered",
                                                                     "similarity": round(similarity, 4), "trace_id": trace_id})
                    return {"status": "suppressed", "reason": "already_remembered", "memory_id": row["id"]}
                if (row["category"], row["business_line"]) == (category, business_line) \
                        and similarity >= max(SUPERSEDE_SIMILARITY, replaces_similarity):
                    replaces, replaces_similarity = row, similarity
            try:
                db.execute("INSERT INTO proposals (id, conversation_id, text, category, business_line, reason, status, origin_message,"
                           " origin_trace_id, proposed_by_actor, created_at, replaces_memory_id)"
                           " VALUES (?,?,?,?,?,?, 'pending', ?,?,?,?,?)",
                           (proposal_id, conversation_id, text, category, business_line, reason, origin_message, trace_id, actor,
                            _iso(self.clock()), replaces["id"] if replaces is not None else None))
            except sqlite3.IntegrityError:                     # one pending proposal at a time
                self._audit(db, "proposal_suppressed", conversation_id=conversation_id, actor=actor, user_message=origin_message,
                            detail={"text": text, "reason": "another_proposal_pending", "trace_id": trace_id})
                return {"status": "suppressed", "reason": "another_proposal_pending"}
            replaced = ({"id": replaces["id"], "text": replaces["text"], "similarity": round(replaces_similarity, 4)}
                        if replaces is not None else None)
            self._audit(db, "proposal_created", conversation_id=conversation_id, proposal_id=proposal_id, actor=actor,
                        memory_id=replaced["id"] if replaced else None, user_message=origin_message,
                        detail={"text": text, "category": category, "business_line": business_line, "reason": reason,
                                "trace_id": trace_id, "replaces": replaced})
            return {"status": "pending", "id": proposal_id, "text": text, "category": category, "business_line": business_line,
                    "replaces": replaced}

    # ------------------------------------------------------------ write path 2: resolve (the only memory write)
    def resolve(self, proposal_id: str, decision: str, *, actor: str | None, user_message: str, label: str,
                confidence: float | None, edited_text: str | None = None) -> dict[str, Any]:
        """decision: approved | edited | rejected | discarded_ambiguous | discarded_topic_change."""
        vector_text = edited_text if decision == "edited" else None
        with self._lock, self._connect() as db:
            proposal = db.execute("SELECT * FROM proposals WHERE id = ? AND status = 'pending'", (proposal_id,)).fetchone()
            if proposal is None:
                return {"status": "not_pending"}
            now = _iso(self.clock())
            base = {"conversation_id": proposal["conversation_id"], "proposal_id": proposal_id, "actor": actor,
                    "user_message": user_message, "label": label, "confidence": confidence}
            if decision not in ("approved", "edited"):
                db.execute("UPDATE proposals SET status = ?, resolved_at = ? WHERE id = ?", (decision, now, proposal_id))
                self._audit(db, f"proposal_{decision}", **base, detail={"text": proposal["text"]})
                return {"status": decision}
            text = (vector_text or proposal["text"]).strip()
            forbidden = check_forbidden(text)
            if forbidden:                                       # an edit cannot smuggle in what a proposal could not
                db.execute("UPDATE proposals SET status = 'blocked', resolved_at = ? WHERE id = ?", (now, proposal_id))
                self._audit(db, "write_blocked", **base, detail={"text": text, "reason": forbidden})
                return {"status": "blocked", "reason": forbidden}
            db.execute("UPDATE proposals SET status = ?, resolved_at = ?, text = ? WHERE id = ?", (decision, now, text, proposal_id))
            self._audit(db, f"proposal_{decision}", **base, detail={"text": text, "original_text": proposal["text"]})
            memory_id, action = self._write(db, text, proposal, actor, base)
        self.consolidate()
        return {"status": decision, "memory_id": memory_id, "write": action, "text": text}

    def _write(self, db, text, proposal, actor, base) -> tuple[str, str]:
        """Insert the approved memory; supersede the one the user was told it replaces (if it is still active)."""
        vector = self._vector(text)
        now = _iso(self.clock())
        memory_id = uuid.uuid4().hex
        db.execute("INSERT INTO memories (id, text, category, business_line, embedding, approved_by, source_proposal_id, created_at)"
                   " VALUES (?,?,?,?,?,?,?,?)", (memory_id, text, proposal["category"], proposal["business_line"],
                                                  json.dumps(vector) if vector is not None else None, actor, proposal["id"], now))
        self._audit(db, "memory_written", **{**base, "memory_id": memory_id},
                    detail={"text": text, "category": proposal["category"], "business_line": proposal["business_line"]})
        old = None
        if proposal["replaces_memory_id"]:
            old = db.execute("SELECT * FROM memories WHERE id = ? AND status = 'active'", (proposal["replaces_memory_id"],)).fetchone()
        if old is None:
            return memory_id, "added"
        db.execute("UPDATE memories SET status = 'superseded', superseded_by = ? WHERE id = ?", (memory_id, old["id"]))
        self._audit(db, "memory_superseded", **{**base, "memory_id": old["id"]},
                    detail={"superseded_by": memory_id, "old_text": old["text"]})
        return memory_id, "superseded_previous"

    # ------------------------------------------------------------ consolidation
    def consolidate(self) -> dict[str, int]:
        """Archive memories unused for UNUSED_DAYS and the least recently used beyond MAX_ACTIVE_PER_LINE per line."""
        archived = {"unused": 0, "over_cap": 0}
        with self._lock, self._connect() as db:
            cutoff = _iso(self.clock() - timedelta(days=UNUSED_DAYS))
            for row in db.execute("SELECT id FROM memories WHERE status = 'active' AND COALESCE(last_used_at, created_at) < ?", (cutoff,)).fetchall():
                db.execute("UPDATE memories SET status = 'archived' WHERE id = ?", (row["id"],))
                self._audit(db, "memory_archived", memory_id=row["id"], detail={"reason": f"unused_{UNUSED_DAYS}_days"})
                archived["unused"] += 1
            for line in BUSINESS_LINES:
                rows = db.execute("SELECT id FROM memories WHERE status = 'active' AND business_line = ?"
                                  " ORDER BY COALESCE(last_used_at, created_at) DESC, created_at DESC", (line,)).fetchall()
                for row in rows[MAX_ACTIVE_PER_LINE:]:
                    db.execute("UPDATE memories SET status = 'archived' WHERE id = ?", (row["id"],))
                    self._audit(db, "memory_archived", memory_id=row["id"], detail={"reason": f"over_cap_{MAX_ACTIVE_PER_LINE}", "business_line": line})
                    archived["over_cap"] += 1
        return archived
