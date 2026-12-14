"""POST /knowledge/query (Hito 7, Phase 3): the router only calls query() from data/pipelines/rag.py.

query() is replaced by a stub, so no Qdrant and no LLM are needed (CI). The real end-to-end run is in
docs/evidence/ai-eng-milestone-rag-knowledge-base/.
"""

from __future__ import annotations

import inspect

import pytest
from fastapi.testclient import TestClient

from app.auth import get_current_user
from app.main import app
from app.routes import knowledge

USER = {"id": 7, "user_uuid": "3b0f6a52-5d3c-4a43-9e44-0e8b8ad1a0a1", "is_active": True, "email": "sdr@example.test", "role": "user"}


@pytest.fixture
def client(monkeypatch):
    calls = []

    def fake_query(question: str) -> str:
        calls.append(question)
        return "Desde 6.200 USD para grupos de hasta 15 personas.\nFuente: pricing-model · Formación corporativa"

    monkeypatch.setattr(knowledge, "rag_query", lambda: fake_query)
    app.dependency_overrides[get_current_user] = lambda: USER
    yield TestClient(app), calls
    app.dependency_overrides.clear()


def test_answers_with_the_generated_text_only(client):
    http, calls = client
    response = http.post("/knowledge/query", json={"question": "  ¿Cuánto cuesta un programa de 8 semanas?  "})
    assert response.status_code == 200
    assert response.json() == {"answer": "Desde 6.200 USD para grupos de hasta 15 personas.\nFuente: pricing-model · Formación corporativa"}
    assert calls == ["¿Cuánto cuesta un programa de 8 semanas?"]   # trimmed question, passed to query() as is


def test_never_returns_chunks_or_scores(client):
    http, _ = client
    body = http.post("/knowledge/query", json={"question": "¿Qué pasa si la terna no me convence?"}).json()
    assert list(body) == ["answer"]
    assert all(word not in str(body) for word in ("score", "chunk_index", "source_document="))


def test_rejects_empty_or_extra_fields(client):
    http, calls = client
    assert http.post("/knowledge/query", json={"question": "  "}).status_code == 422
    assert http.post("/knowledge/query", json={"question": "hola que tal", "k": 50}).status_code == 422
    assert calls == []


def test_requires_a_signed_in_user():
    app.dependency_overrides.clear()
    assert TestClient(app).post("/knowledge/query", json={"question": "¿Cuánto cuesta?"}).status_code == 401


def test_backend_failures_become_a_503_without_details(client, monkeypatch):
    http, _ = client

    def broken(question):
        raise ConnectionError("qdrant at http://qdrant:6333 refused; key=sk-CANARY")

    monkeypatch.setattr(knowledge, "rag_query", lambda: broken)
    response = http.post("/knowledge/query", json={"question": "¿Cuánto cuesta?"})
    assert response.status_code == 503
    assert "CANARY" not in response.text and "qdrant" not in response.text.lower()


def test_router_has_no_retrieval_or_generation_logic():
    source = inspect.getsource(knowledge)
    for forbidden in ("query_points", "embeddings.create", "chat.completions", "QdrantClient", "min_score"):
        assert forbidden not in source, forbidden
    assert knowledge.RAG_PIPELINE.as_posix().endswith("data/pipelines/rag.py") and knowledge.RAG_PIPELINE.exists()
