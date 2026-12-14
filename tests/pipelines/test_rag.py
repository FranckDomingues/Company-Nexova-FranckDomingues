"""Hito 7 — RAG knowledge base: unit tests of retrieve(), generate_answer()/query(), the chunking and setup().

No live services: retrieve() gets a stub Qdrant client and a fake embedder, query() a fake LLM, and setup() runs
against Qdrant's in-memory mode (skipped where qdrant-client is not installed).

    python -m pytest tests/pipelines/test_rag.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


rag = _load("nexova_rag_pipeline_under_test", REPO / "data" / "pipelines" / "rag.py")
process = rag.process

CHUNKS = {
    "pricing": {"company": "nexova", "source_document": "pricing-model", "section": "Formación corporativa",
                "language": "es", "chunk_index": 2, "text": "Programa de 8 semanas: desde 6.200 USD para grupos de hasta 15 personas."},
    "services": {"company": "nexova", "source_document": "service-lines", "section": "Formación corporativa en habilidades blandas y liderazgo",
                 "language": "es", "chunk_index": 2, "text": "Programas de 4, 8 o 12 semanas."},
    "objection": {"company": "nexova", "source_document": "objection-handling", "section": "22% me parece caro comparado con otras firmas.",
                  "language": "es", "chunk_index": 0, "text": "No se debe ofrecer un descuento sobre el 22% sin aprobación de Marcos Ibáñez."},
}


class StubQdrant:
    """Answers query_points with fixed (payload, score) pairs, best first, like Qdrant; records the calls."""

    def __init__(self, hits):
        self.hits, self.calls = hits, []

    def query_points(self, collection_name, query, limit, with_payload):
        self.calls.append({"collection": collection_name, "vector": query, "limit": limit, "with_payload": with_payload})
        return SimpleNamespace(points=[SimpleNamespace(id=i, payload=dict(p), score=s, vector=None)
                                       for i, (p, s) in enumerate(self.hits[:limit])])


class FakeEmbedder:
    def __init__(self):
        self.texts = []

    def __call__(self, text):
        self.texts.append(text)
        return [0.1, 0.2, 0.3]


class FakeLLM:
    def __init__(self, reply="Respuesta generada por el modelo."):
        self.reply, self.requests = reply, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **request):
        self.requests.append(request)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.reply))])


# ---------------------------------------------------------------- retrieve()
def test_retrieve_drops_chunks_below_min_score_and_may_return_fewer_than_k():
    client = StubQdrant([(CHUNKS["pricing"], 0.67), (CHUNKS["services"], 0.38), (CHUNKS["objection"], 0.21)])
    embedder = FakeEmbedder()
    found = rag.retrieve("¿Cuánto cuesta un programa de 8 semanas?", k=5, min_score=0.30, client=client, embedder=embedder)
    assert [c["source_document"] for c in found] == ["pricing-model", "service-lines"]   # 0.21 < 0.30 is excluded
    assert len(found) < 5
    assert client.calls[0]["limit"] == 5 and client.calls[0]["collection"] == "nexova_knowledge"
    assert embedder.texts == ["¿Cuánto cuesta un programa de 8 semanas?"]   # the question goes through embed()


def test_retrieve_returns_nothing_when_no_chunk_reaches_the_threshold():
    client = StubQdrant([(CHUNKS["services"], 0.13), (CHUNKS["pricing"], 0.08)])
    assert rag.retrieve("¿Cuál es la capital de Francia?", min_score=0.30, client=client, embedder=FakeEmbedder()) == []


def test_retrieve_returns_plain_payload_dicts_not_sdk_objects():
    client = StubQdrant([(CHUNKS["pricing"], 0.67)])
    [hit] = rag.retrieve("precio", min_score=0.3, client=client, embedder=FakeEmbedder())
    assert type(hit) is dict
    assert {"company", "source_document", "section", "language", "chunk_index", "text", "score"} <= hit.keys()
    assert hit["score"] == pytest.approx(0.67)


def test_retrieve_default_threshold_is_applied():
    client = StubQdrant([(CHUNKS["pricing"], rag.MIN_SCORE - 0.01)])
    assert rag.retrieve("precio", client=client, embedder=FakeEmbedder()) == []


# ---------------------------------------------------------------- generate_answer() / query()
def test_query_returns_the_generation_model_output_built_from_the_retrieved_context(monkeypatch):
    monkeypatch.setenv("GENERATION_MODEL", "gen-model")
    monkeypatch.setenv("EMBEDDING_MODEL", "embed-model")
    llm = FakeLLM("Desde 6.200 USD para grupos de hasta 15 personas.\nFuente: pricing-model · Formación corporativa")
    monkeypatch.setattr(rag, "retrieve", lambda question: [CHUNKS["pricing"]])
    monkeypatch.setattr(process, "llm_client", lambda: llm)
    answer = rag.query("¿Cuánto cuesta un programa de formación de 8 semanas?")
    assert answer == llm.reply                                   # exactly what the model generated
    assert answer != CHUNKS["pricing"]["text"]                   # not the raw chunk
    [request] = llm.requests
    assert request["model"] == "gen-model"                       # the generation model, not the embedding one
    user = request["messages"][1]["content"]
    assert CHUNKS["pricing"]["text"] in user and "source_document=pricing-model" in user
    assert "¿Cuánto cuesta un programa de formación de 8 semanas?" in user


def test_query_is_retrieve_then_generate_answer(monkeypatch):
    calls = []
    monkeypatch.setattr(rag, "retrieve", lambda q: calls.append(("retrieve", q)) or [CHUNKS["objection"]])
    monkeypatch.setattr(rag, "generate_answer", lambda q, ctx: calls.append(("generate", q, ctx)) or "ok")
    assert rag.query("¿Puedo bajar al 15%?") == "ok"
    assert calls == [("retrieve", "¿Puedo bajar al 15%?"), ("generate", "¿Puedo bajar al 15%?", [CHUNKS["objection"]])]


def test_without_context_the_answer_says_there_is_not_enough_information_and_the_model_is_not_called(monkeypatch):
    llm = FakeLLM("¡Claro! París.")
    monkeypatch.setattr(rag, "retrieve", lambda question: [])
    monkeypatch.setattr(process, "llm_client", lambda: llm)
    answer = rag.query("¿Cuál es la capital de Francia?")
    assert answer == rag.NO_CONTEXT_ANSWER and "No tengo información suficiente" in answer
    assert llm.requests == []


def test_an_empty_model_reply_never_becomes_an_empty_answer(monkeypatch):
    monkeypatch.setenv("GENERATION_MODEL", "gen-model")
    assert rag.generate_answer("x", [CHUNKS["pricing"]], llm=FakeLLM("  ")) == rag.NO_CONTEXT_ANSWER


def test_the_prompt_carries_the_briefing_voice_audience_and_business_rules():
    system = rag.build_messages("q", [CHUNKS["pricing"]])[0]["content"]
    for required in ("vendedor de Nexova", "SDRs", "Marcos Ibáñez", "22%", "promedios", "6 meses", "transparencia",
                     "SOLO la información del CONTEXTO", "Fuente:"):
        assert required in system, required


# ---------------------------------------------------------------- chunking (data/process/rag.py)
def test_every_source_document_gives_at_least_three_self_contained_chunks():
    chunks = process.load_chunks()
    per_doc = {}
    for chunk in chunks:
        per_doc.setdefault(chunk.source_document, []).append(chunk)
    assert set(per_doc) == {"service-lines", "pricing-model", "hiring-process-sla", "objection-handling"}
    assert all(len(items) >= 3 for items in per_doc.values())   # BRIEFING §5
    for chunk in chunks:
        assert re.search(r"[.?:)]$", chunk.text), chunk.text[-40:]   # never cut mid-sentence
        assert [c.chunk_index for c in per_doc[chunk.source_document]] == list(range(len(per_doc[chunk.source_document])))


def test_conditions_stay_with_the_rule_they_qualify():
    by_key = {(c.source_document, c.chunk_index): c.text for c in process.load_chunks()}
    sla = by_key[("hiring-process-sla", 0)]
    assert "8 semanas promedio" in sla and "no una garantía contractual" in sla   # caveat travels with the figures
    for index in range(4):
        objection = by_key[("objection-handling", index)]
        assert objection.startswith('"') and "Respuesta" in objection                # objection + its answer
    assert "22% del salario anual bruto" in by_key[("pricing-model", 0)] and "6 meses" in by_key[("pricing-model", 0)]


def test_payload_follows_the_briefing_structure_and_ids_are_deterministic():
    first, second = process.load_chunks(), process.load_chunks()
    assert [c.point_id for c in first] == [c.point_id for c in second]
    assert len({c.point_id for c in first}) == len(first)
    payload = first[0].payload()
    assert payload.keys() == {"company", "source_document", "section", "language", "chunk_index", "text"}
    assert payload["company"] == "nexova" and payload["language"] == "es" and payload["section"]


def test_embed_refuses_the_generation_model(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "same-model")
    monkeypatch.setenv("GENERATION_MODEL", "same-model")
    with pytest.raises(process.RagConfigError):
        process.embedding_model()


# ---------------------------------------------------------------- setup() idempotency (in-memory Qdrant)
def fake_vector(text: str) -> list[float]:
    digest = hashlib.sha256(text.encode()).digest()
    return [b / 255 + 0.01 for b in digest[:16]]


def test_setup_is_idempotent_and_removes_stale_points():
    qdrant_client = pytest.importorskip("qdrant_client")
    client = qdrant_client.QdrantClient(":memory:")
    first = process.setup(client=client, embedder=fake_vector)
    assert first["points"] == 14 and first["collection"] == "nexova_knowledge"
    client.upsert("nexova_knowledge", points=[qdrant_client.models.PointStruct(
        id="00000000-0000-4000-8000-000000000000", vector=fake_vector("old"), payload={"text": "chunk que ya no existe"})])
    second = process.setup(client=client, embedder=fake_vector)
    assert second["points"] == 14 and second["deleted"] == 1
    third = process.setup(client=client, embedder=fake_vector)
    assert third["points"] == 14 and third["deleted"] == 0
    point = client.retrieve("nexova_knowledge", ids=[process.load_chunks()[0].point_id], with_payload=True)[0]
    assert point.payload["source_document"] == "service-lines" and point.payload["section"]
