"""Nexova knowledge base — Phase 1 of the RAG milestone: chunking, embed() and setup() (Hito 7).

Corpus: the four source documents of the BRIEFING (§2), copied verbatim from the course syllabus to
docs/company-knowledge-base/. Collection: `nexova_knowledge` (BRIEFING, exact name). Payload: the BRIEFING §3
domain structure — company, source_document, section, language, chunk_index, text.

    python data/process/rag.py            # (re)index the four documents; prints the chunk count per document

Environment (read from services/api/.env when not already set; RAG_ENV_FILE overrides the path):
  LLM_BASE_URL, LLM_API_KEY  — the 4Geeks student LLM access (OpenAI-compatible)
  EMBEDDING_MODEL            — the embedding model; never the generation model (embed() refuses that)
  GENERATION_MODEL           — only to check that the two IDs differ
  QDRANT_URL                 — default http://localhost:6333 (Qdrant in docker-compose.yml, development only)

Chunking (docs/rag/rag-design.md): the documents have no sub-headings; their semantic units are paragraphs —
a labelled price list, one numbered service line, one objection with its answer, one rule. A chunk is one
paragraph, never cut, with two merge rules so that no rule loses its condition:
  1. a lead-in paragraph that ends with ':' ("Tiempos de entrega comprometidos por tipo de búsqueda:") joins
     the paragraph it introduces;
  2. a paragraph that refers back to the previous one ("Estos tiempos son promedios…") joins it, so the
     caveat always travels with the figures it qualifies.

Idempotency: deterministic point IDs (uuid5 of company:source_document:chunk_index) + upsert, then the points
of the collection that are no longer produced by the corpus are deleted. Re-running setup() never duplicates.
"""

from __future__ import annotations

import os
import re
import sys
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]
KNOWLEDGE_BASE_DIR = REPO / "docs" / "company-knowledge-base"
COLLECTION = "nexova_knowledge"
COMPANY = "nexova"
LANGUAGE = "es"
# BRIEFING §3: source_document is one of these four ids; §2: the file each one comes from.
SOURCE_DOCUMENTS = {
    "service-lines": "nexova-service-lines.es.md",
    "pricing-model": "nexova-pricing-model.es.md",
    "hiring-process-sla": "nexova-hiring-process-sla.es.md",
    "objection-handling": "nexova-objection-handling.es.md",
}
POINT_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://nexova.example/knowledge")
BACK_REFERENCE = re.compile(r"^(Estos|Estas|Este|Esta|Esto)\b")
SECTION_MAX = 90


@dataclass(frozen=True)
class Chunk:
    source_document: str
    section: str
    chunk_index: int
    text: str
    title: str

    @property
    def point_id(self) -> str:
        return str(uuid.uuid5(POINT_NAMESPACE, f"{COMPANY}:{self.source_document}:{self.chunk_index}"))

    def payload(self) -> dict[str, Any]:
        return {"company": COMPANY, "source_document": self.source_document, "section": self.section,
                "language": LANGUAGE, "chunk_index": self.chunk_index, "text": self.text}

    def embedding_text(self) -> str:
        """What is embedded: document title and section as a header, then the body. The header lets a short
        chunk ("Cada línea de servicio se contrata de forma independiente") match questions about its topic."""
        return f"{self.title} — {self.section}\n{self.text}"


# ---------------------------------------------------------------- chunking
def _paragraphs(markdown: str) -> tuple[str, list[str]]:
    """(document title, paragraphs). Paragraphs are separated by blank lines; hard-wrapped lines are kept."""
    lines = markdown.replace("\r\n", "\n").strip().split("\n")
    title = lines[0].lstrip("#").strip() if lines and lines[0].startswith("#") else ""
    body = "\n".join(lines[1:] if title else lines)
    return title, [block.strip() for block in re.split(r"\n\s*\n", body) if block.strip()]


def _unwrap(paragraph: str) -> str:
    """Join hard-wrapped lines; keep list items (-, 1.) on their own line."""
    out: list[str] = []
    for line in paragraph.split("\n"):
        stripped = line.strip()
        if out and not re.match(r"^([-*]|\d+\.)\s", stripped) and not out[-1].endswith(":"):
            out[-1] = f"{out[-1]} {stripped}"
        else:
            out.append(stripped)
    return "\n".join(out)


def _section_of(paragraph: str) -> str:
    """Section name of a chunk: the label of a labelled block ("Headhunting ejecutivo:"), the name of a numbered
    service line, the objection in quotes, or else the first sentence (shortened)."""
    first = paragraph.split("\n", 1)[0].strip()
    if first.startswith('"') and first.count('"') >= 2:
        return first[1:first.index('"', 1)]
    first = re.sub(r"^\d+\.\s*", "", first)
    if ":" in first and first.index(":") <= SECTION_MAX:
        return first[:first.index(":")].strip()
    sentence = re.split(r"(?<=[.;])\s", first, maxsplit=1)[0].rstrip(".;")
    return sentence if len(sentence) <= SECTION_MAX else sentence[:SECTION_MAX].rsplit(" ", 1)[0] + "…"


def chunk_document(source_document: str, markdown: str) -> list[Chunk]:
    title, paragraphs = _paragraphs(markdown)
    units: list[list[str]] = []
    pending_lead_in: str | None = None
    for paragraph in (_unwrap(p) for p in paragraphs):
        if pending_lead_in is not None:                     # rule 1: lead-in + the paragraph it introduces
            units.append([pending_lead_in, paragraph])
            pending_lead_in = None
        elif BACK_REFERENCE.match(paragraph) and units:     # rule 2: back-reference stays with its rule
            units[-1].append(paragraph)
        elif paragraph.endswith(":") and "\n" not in paragraph:
            pending_lead_in = paragraph
        else:
            units.append([paragraph])
    if pending_lead_in is not None:
        units.append([pending_lead_in])
    chunks = []
    for index, unit in enumerate(units):
        # The section of a lead-in + labelled block is the block's own label; a lead-in + plain list takes the
        # lead-in as its section ("Tiempos de entrega comprometidos por tipo de búsqueda").
        labelled = len(unit) > 1 and unit[0].endswith(":") and bool(re.match(r"^\d+\.\s", unit[1]) or unit[1].split("\n", 1)[0].endswith(":"))
        main = unit[1] if labelled else unit[0]
        chunks.append(Chunk(source_document, _section_of(main), index, "\n".join(unit), title))
    return chunks


def load_chunks(directory: Path = KNOWLEDGE_BASE_DIR) -> list[Chunk]:
    chunks: list[Chunk] = []
    for source_document, filename in SOURCE_DOCUMENTS.items():
        chunks.extend(chunk_document(source_document, (directory / filename).read_text(encoding="utf-8")))
    return chunks


# ---------------------------------------------------------------- configuration
def load_env(path: str | os.PathLike | None = None) -> None:
    """KEY=VALUE file (default services/api/.env) for keys not already set. Values are never printed."""
    env_file = Path(path or os.environ.get("RAG_ENV_FILE") or REPO / "services" / "api" / ".env")
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class RagConfigError(RuntimeError):
    pass


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RagConfigError(f"{name} is not set")
    return value


def embedding_model() -> str:
    model = _required("EMBEDDING_MODEL")
    if model == os.environ.get("GENERATION_MODEL", "").strip():
        raise RagConfigError("EMBEDDING_MODEL must be a dedicated embedding model, not the generation model")
    return model


_llm_client = None


def llm_client():
    """OpenAI-compatible client of the 4Geeks student LLM access (embeddings and chat share it)."""
    global _llm_client
    if _llm_client is None:
        from openai import OpenAI  # imported lazily: tests and the chunker need no SDK

        _llm_client = OpenAI(base_url=_required("LLM_BASE_URL"), api_key=_required("LLM_API_KEY"), timeout=60, max_retries=2)
    return _llm_client


def qdrant_client():
    from qdrant_client import QdrantClient

    return QdrantClient(url=os.environ.get("QDRANT_URL", "http://localhost:6333"), timeout=30)


# ---------------------------------------------------------------- embed
def normalize(text: str) -> str:
    """The only preprocessing, identical at index and query time: Unicode NFC and collapsed whitespace."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def embed(text: str) -> list[float]:
    """Vector of `text` from the dedicated embedding model. Used for chunks (setup) and questions (retrieve)."""
    response = llm_client().embeddings.create(model=embedding_model(), input=[normalize(text)])
    return list(response.data[0].embedding)


# ---------------------------------------------------------------- setup
def setup(client=None, embedder: Callable[[str], list[float]] = embed,
          directory: Path = KNOWLEDGE_BASE_DIR) -> dict[str, Any]:
    """Create the `nexova_knowledge` collection if needed and (re)index every chunk of the corpus.

    Idempotent: deterministic IDs + upsert, then stale points (chunks that no longer exist) are deleted.
    The collection is recreated only if its vector size or distance does not match the embedding model.
    Returns {"collection", "points", "chunks_per_document", "deleted"}.
    """
    from qdrant_client import models

    client = client or qdrant_client()
    chunks = load_chunks(directory)
    vectors = [embedder(chunk.embedding_text()) for chunk in chunks]
    size = len(vectors[0])

    if client.collection_exists(COLLECTION):
        params = client.get_collection(COLLECTION).config.params.vectors
        if params.size != size or params.distance != models.Distance.COSINE:
            client.delete_collection(COLLECTION)
    if not client.collection_exists(COLLECTION):
        client.create_collection(COLLECTION, vectors_config=models.VectorParams(size=size, distance=models.Distance.COSINE))
        for field in ("source_document", "company", "language"):
            client.create_payload_index(COLLECTION, field, models.PayloadSchemaType.KEYWORD)

    client.upsert(COLLECTION, wait=True, points=[
        models.PointStruct(id=chunk.point_id, vector=vector, payload=chunk.payload())
        for chunk, vector in zip(chunks, vectors)])

    wanted = {chunk.point_id for chunk in chunks}
    existing, offset = [], None
    while True:
        page, offset = client.scroll(COLLECTION, limit=256, offset=offset, with_payload=False, with_vectors=False)
        existing.extend(str(point.id) for point in page)
        if offset is None:
            break
    stale = [point_id for point_id in existing if point_id not in wanted]
    if stale:
        client.delete(COLLECTION, points_selector=models.PointIdsList(points=stale), wait=True)

    per_document: dict[str, int] = {}
    for chunk in chunks:
        per_document[chunk.source_document] = per_document.get(chunk.source_document, 0) + 1
    return {"collection": COLLECTION, "points": client.count(COLLECTION, exact=True).count,
            "chunks_per_document": per_document, "deleted": len(stale), "vector_size": size}


def main() -> int:
    load_env()
    result = setup()
    print(f"collection={result['collection']} points={result['points']} vector_size={result['vector_size']} "
          f"deleted_stale={result['deleted']}")
    for source, count in result["chunks_per_document"].items():
        print(f"  {source}: {count} chunks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
