from __future__ import annotations

import os
from functools import lru_cache

from fastapi import FastAPI
from pydantic import BaseModel, Field

MODEL_NAME = os.getenv("BGE_RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")
USE_FP16 = os.getenv("BGE_RERANKER_FP16", "true").strip().lower() in {"1", "true", "yes"}


class RerankRequest(BaseModel):
    query: str
    documents: list[str] = Field(default_factory=list)
    top_n: int | None = None


class RerankResultItem(BaseModel):
    index: int
    relevance_score: float


class RerankResponse(BaseModel):
    results: list[RerankResultItem]


@lru_cache(maxsize=1)
def _get_model():
    from FlagEmbedding import FlagReranker

    return FlagReranker(MODEL_NAME, use_fp16=USE_FP16)


app = FastAPI(title="SmartCope BGE Reranker", version="1.0.0")


@app.on_event("startup")
def _warm_model() -> None:
    _get_model()


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "model": MODEL_NAME}


@app.post("/rerank", response_model=RerankResponse)
def rerank(request: RerankRequest) -> RerankResponse:
    documents = request.documents
    if not documents:
        return RerankResponse(results=[])

    model = _get_model()
    pairs = [[request.query, doc] for doc in documents]
    raw_scores = model.compute_score(pairs, normalize=True)
    if not isinstance(raw_scores, list):
        raw_scores = [raw_scores]

    ranked = sorted(
        ({"index": idx, "relevance_score": float(score)} for idx, score in enumerate(raw_scores)),
        key=lambda item: item["relevance_score"],
        reverse=True,
    )
    top_n = request.top_n if request.top_n and request.top_n > 0 else len(ranked)
    ranked = ranked[:top_n]
    return RerankResponse(results=[RerankResultItem(**item) for item in ranked])
