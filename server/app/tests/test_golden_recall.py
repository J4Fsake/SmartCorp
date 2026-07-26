from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pytest

from app.core.chatbot_contract import ChatbotContractService, RetrievalContract
from app.core.retrieval import RetrievalService
from app.services.reranker import RerankResult

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
AUTHORIZED_DOC_ID = UUID("00000000-0000-0000-0000-000000000002")


class StubBgeReranker:
    name = "bge"

    def rerank(self, query, candidates):
        del query
        return [
            RerankResult(chunk_id=str(item.chunk_id), relevance_score=float(item.score or 0.0))
            for item in candidates
        ]


class StubNoneReranker:
    name = "none"

    def rerank(self, query, candidates):
        del query
        return [
            RerankResult(chunk_id=str(item.chunk_id), relevance_score=float(item.score or 0.0))
            for item in candidates
        ]


class DummyEmbeddingService:
    def embed_dense(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    def embed_sparse(self, texts):
        return [
            type("Sparse", (), {"indices": [0, 1, 2], "values": [0.5, 0.3, 0.2]})()
            for _ in texts
        ]


class GoldenRecallQdrantService:
    def __init__(self, *, chunk_id: str, content: str, document_id: str):
        self.chunk_id = chunk_id
        self.content = content
        self.document_id = document_id
        self.last_query_inputs: dict[str, object] = {}

    def hybrid_search(self, **kwargs):
        self.last_query_inputs = kwargs
        return {
            "points": [
                {
                    "id": self.chunk_id,
                    "score": 0.95,
                    "payload": {
                        "document_id": self.document_id,
                        "chunk_id": self.chunk_id,
                        "content": self.content,
                        "page": 1,
                        "parent_id": "p-golden",
                        "order": 1,
                        "is_active": True,
                    },
                }
            ]
        }


class FakePgQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows


class FakePgDb:
    def __init__(self, *, authorized_ids):
        self._authorized_ids = authorized_ids
        self.query_count = 0

    def query(self, column):
        del column
        self.query_count += 1
        if self.query_count == 1:
            return FakePgQuery([(doc_id,) for doc_id in self._authorized_ids])
        return FakePgQuery([])


def _make_user():
    return type(
        "UserStub",
        (),
        {
            "id": UUID("00000000-0000-0000-0000-000000000001"),
            "role_id": None,
            "role": "admin",
            "role_ref": None,
        },
    )()


def _make_contract():
    return RetrievalContract(
        user_id=UUID("00000000-0000-0000-0000-000000000001"),
        role_id=None,
        role_name="admin",
        allowed_document_ids={AUTHORIZED_DOC_ID},
        now_utc=datetime.now(timezone.utc),
    )


def _load_fixture_cases(fixture_name: str) -> list[dict]:
    payload = json.loads((FIXTURES_DIR / fixture_name).read_text(encoding="utf-8"))
    return payload["cases"]


@pytest.mark.parametrize("fixture_name", ["vi_retrieval_golden.json", "en_retrieval_golden.json"])
def test_golden_recall_fixture_schema(fixture_name: str):
    cases = _load_fixture_cases(fixture_name)
    assert cases
    for case in cases:
        assert case.get("id")
        assert case.get("query")
        assert case.get("content_marker")
        assert case.get("expected_chunk_id")
        assert case.get("reranker_mode") in {"bge", "none"}
        assert int(case.get("top_k", 5)) >= 1


@pytest.mark.parametrize("fixture_name", ["vi_retrieval_golden.json", "en_retrieval_golden.json"])
def test_golden_recall_harness_returns_expected_chunk(monkeypatch, fixture_name: str):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )

    for case in _load_fixture_cases(fixture_name):
        reranker_mode = case["reranker_mode"]
        reranker = StubBgeReranker() if reranker_mode == "bge" else StubNoneReranker()
        qdrant = GoldenRecallQdrantService(
            chunk_id=case["expected_chunk_id"],
            content=case["content_marker"],
            document_id=str(AUTHORIZED_DOC_ID),
        )
        service = RetrievalService(
            db=FakePgDb(authorized_ids={AUTHORIZED_DOC_ID}),
            qdrant_service=qdrant,
            embedding_service=DummyEmbeddingService(),
            reranker=reranker,
        )

        result = service.search(user=_make_user(), query=case["query"], top_k=int(case.get("top_k", 5)))

        chunk_ids = [item["chunk_id"] for item in result.selected_chunks]
        assert case["expected_chunk_id"] in chunk_ids, case["id"]
        assert qdrant.last_query_inputs.get("sparse_indices")
        assert qdrant.last_query_inputs.get("sparse_values")


@pytest.mark.skipif(
    os.getenv("GOLDEN_RECALL_LIVE_INTEGRATION") != "1",
    reason="Set GOLDEN_RECALL_LIVE_INTEGRATION=1 for live Qdrant/API golden recall against re-ingested corpus.",
)
def test_golden_recall_live_integration_placeholder():
    pytest.skip("Live golden recall requires seeded re-ingested corpus and authenticated retrieve API harness.")
