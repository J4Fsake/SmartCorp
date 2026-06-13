#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import yaml


PLACEHOLDER_TOKEN = "REPLACE_WITH_"


@dataclass(slots=True)
class GoldenCase:
    case_id: str
    query: str
    role: str
    expected_document_ids: list[str]
    expected_chunk_ids: list[str]
    negative: bool


@dataclass(slots=True)
class CaseRunResult:
    case_id: str
    role: str
    negative: bool
    chunks: list[dict[str, Any]]
    is_fallback_rate: float
    error: str | None = None


def _load_golden(path: Path) -> list[GoldenCase]:
    cases: list[GoldenCase] = []
    with path.open("r", encoding="utf-8") as handle:
        for index, raw_line in enumerate(handle, start=1):
            line = raw_line.strip()
            if not line:
                continue
            payload = json.loads(line)
            case_id = str(payload.get("id") or f"case-{index}")
            cases.append(
                GoldenCase(
                    case_id=case_id,
                    query=str(payload["query"]),
                    role=str(payload["role"]),
                    expected_document_ids=[str(item) for item in payload.get("expected_document_ids", [])],
                    expected_chunk_ids=[str(item) for item in payload.get("expected_chunk_ids", [])],
                    negative=bool(payload.get("negative", False)),
                )
            )
    return cases


def _load_thresholds(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError("Threshold file must parse to a mapping object.")
    return data


def _load_role_tokens(source: str | None) -> dict[str, str]:
    if not source:
        return {}
    maybe_path = Path(source)
    if maybe_path.exists():
        payload = json.loads(maybe_path.read_text(encoding="utf-8"))
    else:
        payload = json.loads(source)
    if not isinstance(payload, dict):
        raise ValueError("Role token mapping must be a JSON object.")
    return {str(key): str(value) for key, value in payload.items()}


def _post_json(url: str, payload: dict[str, Any], token: str | None, timeout_seconds: float) -> tuple[int, dict[str, Any]]:
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["Cookie"] = f"access_token={token}"
    request = Request(url=url, data=body, headers=headers, method="POST")
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            response_body = response.read().decode("utf-8")
            parsed = json.loads(response_body) if response_body else {}
            return int(response.status), parsed
    except HTTPError as exc:
        response_body = exc.read().decode("utf-8")
        parsed = json.loads(response_body) if response_body else {}
        return int(exc.code), parsed
    except URLError as exc:
        raise RuntimeError(f"Failed to reach retrieval API: {exc}") from exc


def _is_placeholder(value: str) -> bool:
    return PLACEHOLDER_TOKEN in value


def _ndcg_at_k(relevance: list[int], k: int) -> float:
    top = relevance[:k]
    if not top:
        return 0.0
    dcg = 0.0
    for idx, rel in enumerate(top):
        if rel <= 0:
            continue
        dcg += (2**rel - 1) / math.log2(idx + 2)
    ideal = sorted(top, reverse=True)
    idcg = 0.0
    for idx, rel in enumerate(ideal):
        if rel <= 0:
            continue
        idcg += (2**rel - 1) / math.log2(idx + 2)
    if idcg <= 0:
        return 0.0
    return dcg / idcg


def _evaluate_case(case: GoldenCase, result: CaseRunResult) -> dict[str, float]:
    chunk_ids = [str(item.get("chunk_id", "")) for item in result.chunks]
    document_ids = [str(item.get("document_id", "")) for item in result.chunks]

    expected_chunks = {item for item in case.expected_chunk_ids if item and not _is_placeholder(item)}
    expected_docs = {item for item in case.expected_document_ids if item and not _is_placeholder(item)}

    relevance_lookup: set[str] = set(expected_chunks) | set(expected_docs)
    # Recall uses set coverage across both id types of the returned chunks.
    observed_5 = chunk_ids[:5] + document_ids[:5]
    observed_10 = chunk_ids[:10] + document_ids[:10]
    # MRR/nDCG need a single ranked list indexed by returned-chunk POSITION, where
    # each position is relevant if either its chunk_id or document_id is expected.
    # The old code ranked all chunk_ids before all document_ids, so a document-level
    # match landed at rank len(chunks)+1 — capping MRR at 1/(k+1) and zeroing nDCG@10.
    ranked_relevance: list[int] = [
        int(chunk_id in relevance_lookup or document_id in relevance_lookup)
        for chunk_id, document_id in zip(chunk_ids[:10], document_ids[:10])
    ]

    if case.negative:
        if not expected_chunks and not expected_docs:
            leak = float(len(result.chunks) > 0)
        else:
            leak = float(any(item in relevance_lookup for item in observed_10))
        return {
            "recall_at_5": 0.0,
            "recall_at_10": 0.0,
            "mrr": 0.0,
            "ndcg_at_10": 0.0,
            "unauthorized_leak": leak,
        }

    if not relevance_lookup:
        return {
            "recall_at_5": 0.0,
            "recall_at_10": 0.0,
            "mrr": 0.0,
            "ndcg_at_10": 0.0,
            "unauthorized_leak": 0.0,
        }

    relevant_total = len(relevance_lookup)
    retrieved_relevant_5 = len({item for item in observed_5 if item in relevance_lookup})
    retrieved_relevant_10 = len({item for item in observed_10 if item in relevance_lookup})
    recall_at_5 = retrieved_relevant_5 / relevant_total if relevant_total else 0.0
    recall_at_10 = retrieved_relevant_10 / relevant_total if relevant_total else 0.0

    reciprocal_rank = 0.0
    for rank, is_relevant in enumerate(ranked_relevance, start=1):
        if is_relevant:
            reciprocal_rank = 1.0 / rank
            break

    ndcg = _ndcg_at_k(ranked_relevance, 10)
    return {
        "recall_at_5": recall_at_5,
        "recall_at_10": recall_at_10,
        "mrr": reciprocal_rank,
        "ndcg_at_10": ndcg,
        "unauthorized_leak": 0.0,
    }


def _run_case(case: GoldenCase, endpoint: str, top_k: int, token: str | None, timeout_seconds: float) -> CaseRunResult:
    status_code, payload = _post_json(
        url=endpoint,
        payload={"query": case.query, "top_k": top_k},
        token=token,
        timeout_seconds=timeout_seconds,
    )
    if status_code != 200:
        return CaseRunResult(
            case_id=case.case_id,
            role=case.role,
            negative=case.negative,
            chunks=[],
            is_fallback_rate=0.0,
            error=f"status={status_code} payload={payload}",
        )

    chunks = payload.get("chunks") or []
    if not isinstance(chunks, list):
        return CaseRunResult(
            case_id=case.case_id,
            role=case.role,
            negative=case.negative,
            chunks=[],
            is_fallback_rate=0.0,
            error="response chunks is not a list",
        )

    fallback_count = sum(1 for item in chunks if bool(item.get("is_fallback", False)))
    fallback_rate = (fallback_count / len(chunks)) if chunks else 0.0
    return CaseRunResult(
        case_id=case.case_id,
        role=case.role,
        negative=case.negative,
        chunks=chunks,
        is_fallback_rate=fallback_rate,
        error=None,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate retrieval quality and RBAC leakage gates.")
    parser.add_argument("--golden", type=Path, required=True, help="Path to golden_retrieval.jsonl")
    parser.add_argument("--thresholds", type=Path, required=True, help="Path to thresholds.yaml")
    parser.add_argument("--endpoint", default="http://localhost:8000/api/retrieve", help="Retrieve API endpoint")
    parser.add_argument("--role-tokens", default=os.getenv("RETRIEVAL_EVAL_ROLE_TOKENS"), help="JSON string or file path mapping roles to bearer tokens")
    parser.add_argument("--top-k", type=int, default=10, help="Top-k value for retrieval calls")
    parser.add_argument("--timeout-seconds", type=float, default=20.0, help="HTTP timeout per case")
    parser.add_argument("--reranker", default=os.getenv("RETRIEVAL_RERANKER", "unknown"), help="Label for current reranker mode in output")
    parser.add_argument("--output", type=Path, default=None, help="Optional path to write JSON report")
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate golden set and thresholds without calling the retrieve API",
    )
    args = parser.parse_args()

    thresholds = _load_thresholds(args.thresholds)
    top_k = max(1, int(args.top_k or thresholds.get("default_top_k", 10) or 10))
    role_tokens = _load_role_tokens(args.role_tokens)
    cases = _load_golden(args.golden)
    if not cases:
        print("No golden cases found.", file=sys.stderr)
        return 2
    unresolved_cases = [
        case.case_id
        for case in cases
        if any(_is_placeholder(item) for item in case.expected_document_ids + case.expected_chunk_ids)
    ]
    if unresolved_cases:
        print(
            json.dumps(
                {
                    "error": "golden_set_placeholders_detected",
                    "message": "Replace REPLACE_WITH_* IDs in golden set before threshold-gated runs.",
                    "unresolved_case_ids": unresolved_cases,
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    if args.validate_only:
        positive_count = sum(1 for case in cases if not case.negative)
        negative_count = sum(1 for case in cases if case.negative)
        validation_report = {
            "mode": "validate_only",
            "golden": str(args.golden),
            "thresholds": str(args.thresholds),
            "case_count": len(cases),
            "positive_case_count": positive_count,
            "negative_case_count": negative_count,
            "roles": sorted({case.role for case in cases}),
            "placeholder_case_ids": [],
            "checks": {"golden_format_ok": True},
        }
        print(json.dumps(validation_report, ensure_ascii=False, indent=2))
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(validation_report, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0

    case_results: list[CaseRunResult] = []
    evaluation_rows: list[dict[str, Any]] = []
    for case in cases:
        token = role_tokens.get(case.role)
        run_result = _run_case(case, args.endpoint, top_k, token, args.timeout_seconds)
        case_results.append(run_result)
        if run_result.error:
            evaluation_rows.append({"case_id": case.case_id, "error": run_result.error})
            continue
        row = _evaluate_case(case, run_result)
        row["case_id"] = case.case_id
        row["is_fallback_rate"] = run_result.is_fallback_rate
        evaluation_rows.append(row)

    positive_rows = [row for row in evaluation_rows if "error" not in row and not any(c.case_id == row["case_id"] and c.negative for c in cases)]
    negative_rows = [row for row in evaluation_rows if "error" not in row and any(c.case_id == row["case_id"] and c.negative for c in cases)]
    error_rows = [row for row in evaluation_rows if "error" in row]

    recall_at_5_values = [float(row["recall_at_5"]) for row in positive_rows]
    recall_at_10_values = [float(row["recall_at_10"]) for row in positive_rows]
    mrr_values = [float(row["mrr"]) for row in positive_rows]
    ndcg_values = [float(row["ndcg_at_10"]) for row in positive_rows]
    leak_values = [float(row["unauthorized_leak"]) for row in negative_rows]
    fallback_values = [float(row.get("is_fallback_rate", 0.0)) for row in evaluation_rows if "error" not in row]

    metrics = {
        "recall_at_5": (sum(recall_at_5_values) / len(recall_at_5_values)) if recall_at_5_values else 0.0,
        "recall_at_10": (sum(recall_at_10_values) / len(recall_at_10_values)) if recall_at_10_values else 0.0,
        "mrr": (sum(mrr_values) / len(mrr_values)) if mrr_values else 0.0,
        "ndcg_at_10": (sum(ndcg_values) / len(ndcg_values)) if ndcg_values else 0.0,
        "unauthorized_leak_rate": (sum(leak_values) / len(leak_values)) if leak_values else 0.0,
        "is_fallback_rate": (sum(fallback_values) / len(fallback_values)) if fallback_values else 0.0,
    }

    checks = {
        "recall_at_5_min": metrics["recall_at_5"] >= float(thresholds.get("recall_at_5_min", 0.0)),
        "recall_at_10_min": metrics["recall_at_10"] >= float(thresholds.get("recall_at_10_min", 0.0)),
        "mrr_min": metrics["mrr"] >= float(thresholds.get("mrr_min", 0.0)),
        "ndcg_at_10_min": metrics["ndcg_at_10"] >= float(thresholds.get("ndcg_at_10_min", 0.0)),
        "unauthorized_leak_rate_max": metrics["unauthorized_leak_rate"] <= float(thresholds.get("unauthorized_leak_rate_max", 0.0)),
    }

    report = {
        "reranker": args.reranker,
        "endpoint": args.endpoint,
        "top_k": top_k,
        "case_count": len(cases),
        "positive_case_count": len(positive_rows),
        "negative_case_count": len(negative_rows),
        "error_case_count": len(error_rows),
        "metrics": metrics,
        "checks": checks,
        "cases": evaluation_rows,
    }
    report_json = json.dumps(report, ensure_ascii=False, indent=2)
    print(report_json)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report_json, encoding="utf-8")

    if error_rows:
        return 1
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
