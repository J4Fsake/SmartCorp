from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Protocol

import requests


@dataclass(slots=True)
class RerankCandidate:
    chunk_id: str
    content: str
    score: float
    metadata: dict[str, Any]


@dataclass(slots=True)
class RerankResult:
    chunk_id: str
    relevance_score: float


class Reranker(Protocol):
    name: str

    def rerank(self, query: str, candidates: list[RerankCandidate]) -> list[RerankResult]:
        ...


class NoopReranker:
    name = "none"

    def rerank(self, query: str, candidates: list[RerankCandidate]) -> list[RerankResult]:
        return [
            RerankResult(chunk_id=item.chunk_id, relevance_score=float(item.score or 0.0))
            for item in candidates
        ]


class BgeReranker:
    name = "bge"

    def __init__(self, *, endpoint: str, timeout_seconds: float, connect_timeout_seconds: float):
        self.endpoint = endpoint
        self.timeout_seconds = timeout_seconds
        self.connect_timeout_seconds = connect_timeout_seconds

    def rerank(self, query: str, candidates: list[RerankCandidate]) -> list[RerankResult]:
        payload = {
            "query": query,
            "documents": [item.content for item in candidates],
            "top_n": len(candidates),
        }
        response = requests.post(
            self.endpoint,
            json=payload,
            timeout=(self.connect_timeout_seconds, self.timeout_seconds),
        )
        response.raise_for_status()
        return _parse_rerank_response(response.json(), candidates)


class CohereReranker:
    name = "cohere"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float,
        connect_timeout_seconds: float,
    ):
        if not api_key:
            raise ValueError("COHERE_API_KEY is required when RETRIEVAL_RERANKER=cohere")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.connect_timeout_seconds = connect_timeout_seconds

    def rerank(self, query: str, candidates: list[RerankCandidate]) -> list[RerankResult]:
        payload = {
            "model": self.model,
            "query": query,
            "documents": [item.content for item in candidates],
            "top_n": len(candidates),
            "return_documents": False,
        }
        response = requests.post(
            "https://api.cohere.com/v2/rerank",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=(self.connect_timeout_seconds, self.timeout_seconds),
        )
        response.raise_for_status()
        return _parse_rerank_response(response.json(), candidates)


_SEMAPHORE_LOCK = threading.Lock()
_SEMAPHORE_POOL: dict[int, threading.BoundedSemaphore] = {}


def _get_process_semaphore(max_concurrency: int) -> threading.BoundedSemaphore:
    cap = max(1, int(max_concurrency))
    with _SEMAPHORE_LOCK:
        semaphore = _SEMAPHORE_POOL.get(cap)
        if semaphore is None:
            semaphore = threading.BoundedSemaphore(cap)
            _SEMAPHORE_POOL[cap] = semaphore
        return semaphore


class BoundedReranker:
    def __init__(self, inner: Reranker, *, timeout_seconds: float, max_concurrency: int):
        self._inner = inner
        self._timeout_seconds = max(0.1, float(timeout_seconds))
        self._semaphore = _get_process_semaphore(max_concurrency)
        self.name = getattr(inner, "name", "unknown")

    def rerank(self, query: str, candidates: list[RerankCandidate]) -> list[RerankResult]:
        acquired = self._semaphore.acquire(timeout=self._timeout_seconds)
        if not acquired:
            raise TimeoutError("reranker concurrency slot acquire timeout")
        try:
            return self._inner.rerank(query, candidates)
        finally:
            self._semaphore.release()


def _parse_rerank_response(payload: dict[str, Any], candidates: list[RerankCandidate]) -> list[RerankResult]:
    raw_results = payload.get("results", [])
    if not isinstance(raw_results, list):
        raise ValueError("reranker response is missing 'results'")

    parsed: list[RerankResult] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        idx = item.get("index")
        if not isinstance(idx, int):
            continue
        if idx < 0 or idx >= len(candidates):
            continue
        score = float(item.get("relevance_score", 0.0) or 0.0)
        parsed.append(RerankResult(chunk_id=candidates[idx].chunk_id, relevance_score=score))

    if not parsed:
        raise ValueError("reranker returned no valid results")
    return parsed


def create_reranker(settings: Any) -> Reranker:
    mode = str(getattr(settings, "RETRIEVAL_RERANKER", "none") or "none").strip().lower()
    timeout_seconds = float(getattr(settings, "RERANKER_TIMEOUT_SECONDS", 2.5) or 2.5)
    connect_timeout_seconds = float(getattr(settings, "RERANKER_CONNECT_TIMEOUT_SECONDS", 1.0) or 1.0)
    max_concurrency = int(getattr(settings, "RERANKER_MAX_CONCURRENCY", 2) or 2)

    if mode == "cohere":
        base = CohereReranker(
            api_key=str(getattr(settings, "COHERE_API_KEY", "") or ""),
            model=str(getattr(settings, "COHERE_RERANK_MODEL", "rerank-v3.5") or "rerank-v3.5"),
            timeout_seconds=timeout_seconds,
            connect_timeout_seconds=connect_timeout_seconds,
        )
    elif mode == "bge":
        base = BgeReranker(
            endpoint=str(getattr(settings, "BGE_RERANKER_URL", "http://localhost:8001/rerank")),
            timeout_seconds=timeout_seconds,
            connect_timeout_seconds=connect_timeout_seconds,
        )
    else:
        base = NoopReranker()

    return BoundedReranker(
        base,
        timeout_seconds=timeout_seconds,
        max_concurrency=max_concurrency,
    )
