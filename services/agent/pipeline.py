"""Loads data/pipelines/rag.py once (data/ is not an installed package) — the same module object the
POST /knowledge/query router uses, so retrieve() and generate_answer() exist only there."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

RAG_PIPELINE = Path(__file__).resolve().parents[2] / "data" / "pipelines" / "rag.py"
MODULE_NAME = "nexova_rag_pipeline"


class PipelineUnavailable(RuntimeError):
    pass


def rag_pipeline() -> ModuleType:
    if MODULE_NAME in sys.modules:
        return sys.modules[MODULE_NAME]
    if not RAG_PIPELINE.is_file():
        raise PipelineUnavailable(f"{RAG_PIPELINE} not found")
    spec = importlib.util.spec_from_file_location(MODULE_NAME, RAG_PIPELINE)
    if spec is None or spec.loader is None:
        raise PipelineUnavailable(f"cannot load {RAG_PIPELINE}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(MODULE_NAME, None)
        raise
    return module
