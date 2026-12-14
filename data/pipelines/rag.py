"""Nexova knowledge base — Phase 2 of the RAG milestone: retrieve(), generate_answer() and query() (Hito 7).

Audience and voice (BRIEFING §1): Marcos Ibáñez's 18 account managers and SDRs, before or during a call with a
prospect. Answers sound like a Nexova seller — confident, oriented to closing — and never invent commercial
conditions. Business rules (BRIEFING §4, §6) are in SYSTEM_PROMPT.

    query(question)  = generate_answer(question, retrieve(question))   # the only entry point for consumers

retrieve() and generate_answer() stay separate so the LangGraph agent (task 21) can call them as two steps.
Imports of the Qdrant and OpenAI SDKs are lazy (data/process/rag.py): the unit tests run with stubs only.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]


def _load_process_module():
    """data/process/rag.py (embed, configuration); loaded by path because both files are named rag.py."""
    name = "nexova_rag_process"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, REPO / "data" / "process" / "rag.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


process = _load_process_module()
logger = logging.getLogger("nexova.rag")

# Cosine similarity below which a chunk is not used. Tuned on data/eval/test-queries.json (docs/rag/rag-design.md):
# the expected chunks of the 14 test questions score 0.34–0.74 (13 of them ≥ 0.52), the best chunk of the 6
# out-of-domain questions ≤ 0.13, and "¿Podemos ofrecer un 15% en lugar del 22%?" needs its objection chunk
# (0.41) to refer the discount to Marcos Ibáñez. 0.30 keeps all of those and drops the off-topic ones.
# Questions that mention Nexova but are not covered (offices, holidays: 0.43–0.50) cannot be separated by a
# threshold; the prompt's rule 1 makes the model say the context does not cover them. RAG_MIN_SCORE overrides.
MIN_SCORE = float(os.environ.get("RAG_MIN_SCORE", "0.30"))
DEFAULT_K = 5

NO_CONTEXT_ANSWER = (
    "No tengo información suficiente en la base de conocimiento de Nexova para responder a esa pregunta. "
    "No te doy una cifra ni una condición que no esté documentada: consúltalo con tu account manager senior "
    "o con Marcos Ibáñez antes de comprometer nada con el prospecto."
)

SYSTEM_PROMPT = """Eres el asistente comercial interno de Nexova. Te consultan los account managers y SDRs del equipo de \
Marcos Ibáñez (Director de Ventas) antes o durante una llamada con un prospecto.

Voz: responde como un vendedor de Nexova, en español, con seguridad y orientado a cerrar: frases que el SDR pueda \
decir tal cual al prospecto, destacando el valor (garantía, verificación de referencias, proceso) sin exagerar.

Reglas obligatorias:
1. Usa SOLO la información del CONTEXTO. Si el contexto no cubre la pregunta, dilo explícitamente y no completes \
con conocimiento propio.
2. Copia exactamente cualquier porcentaje, importe, plazo o número de candidatos del contexto; nunca los redondees \
ni inventes otros.
3. Nunca ofrezcas ni sugieras un descuento sobre la tarifa del 22%: indica que cualquier descuento requiere la \
aprobación de Marcos Ibáñez. Lo mismo para cualquier condición comercial que no esté en el contexto: di que \
requiere aprobación, no la inventes.
4. Presenta los tiempos de entrega siempre como promedios, no como garantías. La única garantía contractual es la \
de reemplazo de 6 meses.
5. Sobre clientes de la competencia, mantén la transparencia que indica el contexto: nunca ocultes que Nexova \
puede haber trabajado con competidores.
6. Sé breve: 2 a 5 frases. Termina con una línea «Fuente: <source_document> · <section>» por cada fragmento usado."""


def _scored(question: str, k: int, client, embedder: Callable[[str], list[float]]) -> list[dict[str, Any]]:
    vector = embedder(question)
    response = client.query_points(process.COLLECTION, query=vector, limit=k, with_payload=True)
    return [{**dict(point.payload or {}), "score": float(point.score)} for point in response.points]


def retrieve(query: str, *, k: int = DEFAULT_K, min_score: float = MIN_SCORE, client=None,
             embedder: Callable[[str], list[float]] | None = None) -> list[dict[str, Any]]:
    """Embed the question, take the k nearest chunks from `nexova_knowledge`, drop those below `min_score`.

    Returns the surviving payloads (BRIEFING §3 fields + `text`) with their cosine `score`, best first —
    possibly fewer than k, possibly none. Never SDK objects.
    """
    client = client or process.qdrant_client()
    embedder = embedder or process.embed
    hits = _scored(query, k, client, embedder)
    kept = [hit for hit in hits if hit["score"] >= min_score]
    logger.info("retrieve k=%d min_score=%.2f kept=%d/%d %s", k, min_score, len(kept), len(hits),
                [(h.get("source_document"), h.get("chunk_index"), round(h["score"], 3)) for h in hits])
    return kept


def build_messages(question: str, context: list[dict[str, Any]]) -> list[dict[str, str]]:
    blocks = "\n\n".join(
        f"[{i}] source_document={c.get('source_document')} · section={c.get('section')}\n{c.get('text', '')}"
        for i, c in enumerate(context, start=1))
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"CONTEXTO:\n{blocks}\n\nPREGUNTA DEL SDR:\n{question}"}]


def generate_answer(question: str, context: list[dict[str, Any]], *, llm=None, model: str | None = None) -> str:
    """Prompt + generation model → the answer. With no context above the threshold it returns NO_CONTEXT_ANSWER
    without calling the model: there is nothing it could answer from, and nothing must be invented."""
    if not context:
        return NO_CONTEXT_ANSWER
    llm = llm or process.llm_client()
    model = model or process._required("GENERATION_MODEL")
    response = llm.chat.completions.create(model=model, messages=build_messages(question, context), temperature=0.1)
    answer = (response.choices[0].message.content or "").strip()
    return answer or NO_CONTEXT_ANSWER


def query(question: str) -> str:
    """The single entry point for external consumers (POST /knowledge/query): retrieve() + generate_answer()."""
    return generate_answer(question, retrieve(question))
