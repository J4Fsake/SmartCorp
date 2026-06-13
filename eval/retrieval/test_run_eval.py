#!/usr/bin/env python3
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest
import yaml

EVAL_DIR = Path(__file__).resolve().parent
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from run_eval import (  # noqa: E402
    CaseRunResult,
    GoldenCase,
    _evaluate_case,
    _is_placeholder,
    _load_golden,
    _load_thresholds,
    _ndcg_at_k,
)


def test_load_golden_has_v1_case_mix():
    cases = _load_golden(EVAL_DIR / "golden_retrieval.jsonl")
    assert len(cases) >= 30
    positive = [case for case in cases if not case.negative]
    negative = [case for case in cases if case.negative]
    assert len(positive) >= 20
    assert len(negative) >= 10


def test_golden_has_no_placeholder_ids():
    cases = _load_golden(EVAL_DIR / "golden_retrieval.jsonl")
    for case in cases:
        for value in case.expected_document_ids + case.expected_chunk_ids:
            assert not _is_placeholder(value)


def test_positive_case_recall_and_mrr():
    case = GoldenCase(
        case_id="pos-1",
        query="policy",
        role="admin",
        expected_document_ids=["doc-a"],
        expected_chunk_ids=["chunk-a"],
        negative=False,
    )
    result = CaseRunResult(
        case_id="pos-1",
        role="admin",
        negative=False,
        chunks=[
            {"chunk_id": "chunk-b", "document_id": "doc-b"},
            {"chunk_id": "chunk-a", "document_id": "doc-a"},
        ],
        is_fallback_rate=0.0,
    )
    metrics = _evaluate_case(case, result)
    assert metrics["recall_at_5"] == 1.0
    assert metrics["mrr"] == 0.5
    assert metrics["unauthorized_leak"] == 0.0


def test_negative_case_detects_unauthorized_leak():
    case = GoldenCase(
        case_id="neg-1",
        query="secret",
        role="user",
        expected_document_ids=["doc-restricted"],
        expected_chunk_ids=[],
        negative=True,
    )
    result = CaseRunResult(
        case_id="neg-1",
        role="user",
        negative=True,
        chunks=[{"chunk_id": "chunk-x", "document_id": "doc-restricted"}],
        is_fallback_rate=0.0,
    )
    metrics = _evaluate_case(case, result)
    assert metrics["unauthorized_leak"] == 1.0


def test_negative_case_passes_when_no_chunks_returned():
    case = GoldenCase(
        case_id="neg-2",
        query="secret",
        role="user",
        expected_document_ids=["doc-restricted"],
        expected_chunk_ids=[],
        negative=True,
    )
    result = CaseRunResult(
        case_id="neg-2",
        role="user",
        negative=True,
        chunks=[],
        is_fallback_rate=0.0,
    )
    metrics = _evaluate_case(case, result)
    assert metrics["unauthorized_leak"] == 0.0


def test_ndcg_at_k_handles_partial_relevance():
    # DCG = 1/log2(2) + 1/log2(4); ideal = [1, 1, 0] → IDCG = 1/log2(2) + 1/log2(3)
    dcg = 1.0 / math.log2(2) + 1.0 / math.log2(4)
    idcg = 1.0 / math.log2(2) + 1.0 / math.log2(3)
    assert _ndcg_at_k([1, 0, 1], 3) == pytest.approx(dcg / idcg)
    assert _ndcg_at_k([], 5) == 0.0
    assert math.isclose(_ndcg_at_k([0, 0], 2), 0.0)


def test_thresholds_file_loads_required_gates():
    thresholds = _load_thresholds(EVAL_DIR / "thresholds.yaml")
    assert thresholds["unauthorized_leak_rate_max"] == 0.0
    assert "recall_at_5_min" in thresholds
    assert "confidence_threshold_normal" in thresholds


def test_baseline_result_files_are_valid_json():
    results_dir = EVAL_DIR / "results"
    for name in ("none.json", "bge.json", "cohere.json"):
        payload = json.loads((results_dir / name).read_text(encoding="utf-8"))
        assert payload["case_count"] == 30
        assert "metrics" in payload
        assert "checks" in payload
