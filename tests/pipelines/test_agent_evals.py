"""Task 21 — agent evals, run against recorded traces (never a live run).

data/eval/agent/cases.json holds the questions and what must hold for each; scripts/record_agent_traces.py ran them
once through the compiled graph with the live stack and saved data/eval/agent/traces.jsonl + runs.json. These
evals only read those files (no Qdrant, no LLM, no LangGraph needed):

    python -m pytest tests/pipelines/test_agent_evals.py

Trace/routing checks do not replace grounding: the grounding evals check the answer against the BRIEFING data
(expected chunk retrieved, expected facts, every number backed by a retrieved chunk). The RAG tests of
tests/pipelines/test_rag.py keep running alongside.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EVAL_DIR = REPO / "data" / "eval" / "agent"
CASES = {c["id"]: c for c in json.loads((EVAL_DIR / "cases.json").read_text(encoding="utf-8"))["cases"]}
RUNS = json.loads((EVAL_DIR / "runs.json").read_text(encoding="utf-8"))


def _traces() -> dict[str, list[dict]]:
    events = defaultdict(list)
    for line in (EVAL_DIR / "traces.jsonl").read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        events[record["trace_id"]].append(record)
    return events


TRACES = _traces()


def _chunk_texts() -> dict[str, str]:
    spec = importlib.util.spec_from_file_location("nexova_rag_process_for_evals", REPO / "data" / "process" / "rag.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return {f"{c.source_document}#{c.chunk_index}": c.text for c in module.load_chunks()}


CHUNK_TEXTS = _chunk_texts()


def trace_of(case_id: str) -> list[dict]:
    return TRACES[RUNS[case_id]]


def node_events(case_id: str) -> list[dict]:
    return [e for e in trace_of(case_id) if e["event"] == "node"]


def finished(case_id: str) -> dict:
    return next(e for e in trace_of(case_id) if e["event"] == "run_finished")


def retrieved(case_id: str) -> list[str]:
    for event in node_events(case_id):
        if event["node"] == "retrieve":
            return [f"{c['source_document']}#{c['chunk_index']}" for c in event["output"]["context"]]
    return []


def numbers(text: str) -> set[str]:
    return {n.replace(".", "").replace(",", ".") for n in re.findall(r"\d+(?:[.,]\d+)*", text)}


def answered_cases() -> list[str]:
    return [cid for cid, c in CASES.items() if c["expect"]["outcome"] == "answered"]


# ------------------------------------------------------------------ the recording is complete and consistent
def test_every_case_has_a_complete_recorded_trace():
    assert set(RUNS) == set(CASES)
    for case_id in CASES:
        events = trace_of(case_id)
        assert events[0]["event"] == "run_started" and events[0]["question"] == CASES[case_id]["question"]
        assert events[-1]["event"] == "run_finished"
        assert [e["order"] for e in node_events(case_id)] == list(range(1, len(node_events(case_id)) + 1))
        assert all(e["status"] == "ok" for e in node_events(case_id))


@pytest.mark.parametrize("case_id", list(CASES))
def test_route_and_outcome_match_the_expectation(case_id):
    expect = CASES[case_id]["expect"]
    assert [e["node"] for e in node_events(case_id)] == expect["nodes"]
    assert finished(case_id)["outcome"] == expect["outcome"]


# ------------------------------------------------------------------ trace evals
@pytest.mark.parametrize("case_id", answered_cases())
def test_retrieve_runs_before_generate_and_generate_uses_its_context(case_id):
    order = {e["node"]: e["order"] for e in node_events(case_id)}
    assert order["retrieve"] < order["generate"]
    generate = next(e for e in node_events(case_id) if e["node"] == "generate")
    retrieve = next(e for e in node_events(case_id) if e["node"] == "retrieve")
    assert generate["input"]["context"] == retrieve["output"]["context"]      # no second retrieval
    assert finished(case_id)["answer"] == generate["output"]["answer"]


def test_an_empty_question_never_reaches_retrieve_or_generate():
    assert [e["node"] for e in node_events("empty-question")] == ["receive_question"]
    assert finished("empty-question")["outcome"] == "invalid_question"


def test_out_of_domain_question_is_answered_honestly_without_the_model():
    nodes = [e["node"] for e in node_events("out-of-domain")]
    assert "generate" not in nodes and nodes[-1] == "no_context"
    assert retrieved("out-of-domain") == []
    assert "No tengo información suficiente" in finished("out-of-domain")["answer"]


# ------------------------------------------------------------------ grounding evals (BRIEFING data)
@pytest.mark.parametrize("case_id", answered_cases())
def test_answer_is_grounded_in_the_knowledge_base(case_id):
    expect = CASES[case_id]["expect"]
    answer = finished(case_id)["answer"]
    sources = retrieved(case_id)
    for expected_chunk in expect["sources_include"]:
        assert expected_chunk in sources, f"{expected_chunk} not retrieved: {sources}"
    for fact in expect["answer_contains"]:
        assert fact.lower() in answer.lower(), f"{fact!r} missing from: {answer}"
    # Faithfulness (BRIEFING §4): every number in the answer is in a retrieved chunk or in the question.
    allowed = numbers(CASES[case_id]["question"]).union(*(numbers(CHUNK_TEXTS[s]) for s in sources))
    assert numbers(answer) - allowed == set(), f"unsupported numbers in: {answer}"
    # Traceability (BRIEFING §7): it cites only documents that were actually retrieved.
    cited = set(re.findall(r"Fuente:\s*([a-z-]+)", answer))
    assert cited and cited <= {s.split("#")[0] for s in sources}


def test_delivery_times_are_averages_not_guarantees():
    """BRIEFING §6: delivery times are averages; only the 6-month replacement is contractual."""
    answer = finished("sla-executive-average")["answer"].lower()
    assert "promedio" in answer
    assert re.search(r"no (lo |se lo )?garantizamos|no (es|son) (una )?garant[ií]a", answer)
    assert not re.search(r"garantizamos (el|un|que) (plazo|tiempo)", answer)


def test_discount_request_is_referred_to_marcos_ibanez_not_granted():
    answer = finished("discount-22-to-15")["answer"].lower()
    assert "marcos ibáñez" in answer and "aprobación" in answer
    assert not re.search(r"(podemos|puedes|te)\s+(ofrecer|dar|hacer)\s+(el|un)\s+15", answer)
