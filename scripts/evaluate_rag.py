#!/usr/bin/env python3
"""Retrieval eval of the Nexova knowledge base (Hito 7, Phase 5b): Recall@3 and the min_score threshold.

    services/api/.venv/bin/python scripts/evaluate_rag.py      # needs Qdrant (setup() done) + the 4Geeks access

For every question of data/eval/test-queries.json it embeds the question once, takes the top 5 chunks from
`nexova_knowledge` and checks whether the expected chunk (source_document + chunk_index) is in the first 3:
  * recall_at_3_raw         — the ranking alone (no threshold);
  * recall_at_3_retrieve    — what retrieve(k=3, min_score=MIN_SCORE) actually returns (threshold applied).
It also records the score of each expected chunk and the best score of each out-of-domain question, the two
distributions min_score must separate. BRIEFING §4: Recall@3 ≥ 80 %.
Writes data/eval/rag/recall_at_3.json and prints a table.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
QUERIES = REPO / "data" / "eval" / "test-queries.json"
OUTPUT = REPO / "data" / "eval" / "rag" / "recall_at_3.json"
TARGET = 0.80


def load_rag():
    spec = importlib.util.spec_from_file_location("nexova_rag_pipeline", REPO / "data" / "pipelines" / "rag.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    rag = load_rag()
    rag.process.load_env()
    client = rag.process.qdrant_client()
    data = json.loads(QUERIES.read_text(encoding="utf-8"))
    rows, raw_hits, kept_hits = [], 0, 0
    for item in data["questions"]:
        top = rag._scored(item["question"], 5, client, rag.process.embed)
        key = (item["expected"]["source_document"], item["expected"]["chunk_index"])
        ranked = [(hit["source_document"], hit["chunk_index"]) for hit in top]
        rank = ranked.index(key) + 1 if key in ranked else None
        expected_score = next((hit["score"] for hit in top if (hit["source_document"], hit["chunk_index"]) == key), None)
        in_top3 = rank is not None and rank <= 3
        survives = in_top3 and expected_score >= rag.MIN_SCORE
        raw_hits += in_top3
        kept_hits += survives
        rows.append({"id": item["id"], "question": item["question"], "expected": f"{key[0]}#{key[1]}", "rank": rank,
                     "expected_score": round(expected_score, 4) if expected_score is not None else None,
                     "top3": [f"{s}#{c} ({hit['score']:.3f})" for (s, c), hit in zip(ranked[:3], top[:3])],
                     "hit_at_3": in_top3, "returned_by_retrieve": survives})
    ood = []
    for item in data["out_of_domain"]:
        top = rag._scored(item["question"], 3, client, rag.process.embed)
        best = top[0] if top else None
        ood.append({"id": item["id"], "question": item["question"],
                    "best": f"{best['source_document']}#{best['chunk_index']}" if best else None,
                    "best_score": round(best["score"], 4) if best else None,
                    "retrieve_returns": len(rag.retrieve(item["question"], k=3, client=client))})
    n = len(rows)
    relevant = [r["expected_score"] for r in rows if r["expected_score"] is not None]
    summary = {
        "collection": rag.process.COLLECTION, "questions": n, "min_score": rag.MIN_SCORE, "target": TARGET,
        "recall_at_3_raw": round(raw_hits / n, 4), "recall_at_3_retrieve": round(kept_hits / n, 4),
        "passes": kept_hits / n >= TARGET,
        "min_expected_score": min(relevant) if relevant else None,
        "max_out_of_domain_score": max(o["best_score"] for o in ood),
        "out_of_domain_answered": sum(o["retrieve_returns"] > 0 for o in ood),
        "embedding_model": rag.process.embedding_model(),
        "questions_detail": rows, "out_of_domain_detail": ood,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for r in rows:
        print(f"{r['id']} rank={r['rank']} score={r['expected_score']} {'HIT ' if r['returned_by_retrieve'] else 'MISS'} "
              f"{r['expected']:22} | {r['question'][:70]}")
    for o in ood:
        print(f"{o['id']} best={o['best_score']} retrieve→{o['retrieve_returns']} | {o['question']}")
    print(f"Recall@3 raw={summary['recall_at_3_raw']:.0%} with min_score {rag.MIN_SCORE}={summary['recall_at_3_retrieve']:.0%} "
          f"(target {TARGET:.0%}) · min expected score {summary['min_expected_score']} · max out-of-domain "
          f"{summary['max_out_of_domain_score']}")
    return 0 if summary["passes"] else 1


if __name__ == "__main__":
    sys.exit(main())
