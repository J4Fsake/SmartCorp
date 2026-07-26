from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.core.chatbot_contract import ChatbotContractService, RetrievalContract
from app.core.retrieval import RetrievalDependencyError, RetrievalService
from app.services.reranker import RerankResult

AUTHORIZED_DOC_ID = UUID("00000000-0000-0000-0000-000000000002")
UNAUTHORIZED_DOC_ID = UUID("00000000-0000-0000-0000-000000000099")


class DummyEmbeddingService:
    def embed_dense(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    def embed_sparse(self, texts):
        return [
            type("Sparse", (), {"indices": [0, 1], "values": [0.5, 0.3]})()
            for _ in texts
        ]


class EmptySparseEmbeddingService:
    def embed_dense(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    def embed_sparse(self, texts):
        return [type("Sparse", (), {"indices": [], "values": []})() for _ in texts]


class SparseEmbeddingService:
    def embed_dense(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    def embed_sparse(self, texts):
        return [
            type("Sparse", (), {"indices": [0, 1, 2], "values": [0.5, 0.3, 0.2]})()
            for _ in texts
        ]


class TrackingEmbeddingService:
    def __init__(self):
        self.dense_inputs: list[str] = []
        self.sparse_inputs: list[str] = []

    def embed_dense(self, texts):
        self.dense_inputs.extend(texts)
        return [[0.1, 0.2, 0.3] for _ in texts]

    def embed_sparse(self, texts):
        self.sparse_inputs.extend(texts)
        return [
            type("Sparse", (), {"indices": [0, 1, 2], "values": [0.5, 0.3, 0.2]})()
            for _ in texts
        ]


class DummyQdrantService:
    def __init__(self):
        self.last_kwargs = {}
        self.last_citation_batch = {}
        self.last_evidence_batch = {}

    def hybrid_search(self, **kwargs):
        self.last_kwargs = kwargs
        return {
            "points": [
                {
                    "id": "chunk-1",
                    "score": 0.7,
                    "payload": {
                        "document_id": "00000000-0000-0000-0000-000000000002",
                        "chunk_id": "chunk-1",
                        "content": "Policy alpha",
                        "page": 1,
                        "parent_id": "p-1",
                        "order": 1,
                        "is_active": True,
                    },
                },
                {
                    "id": "chunk-2",
                    "score": 0.6,
                    "payload": {
                        "document_id": "00000000-0000-0000-0000-000000000002",
                        "chunk_id": "chunk-2",
                        "content": "Policy beta",
                        "page": 2,
                        "parent_id": "p-1",
                        "order": 2,
                        "is_active": True,
                    },
                },
            ]
        }

    def get_document_citations_batch(self, *, document_ids, chunk_ids):
        self.last_citation_batch = {
            "document_ids": sorted(document_ids),
            "chunk_ids": sorted(chunk_ids),
        }
        return [
            {
                "document_id": "00000000-0000-0000-0000-000000000002",
                "chunk_id": "chunk-2",
                "page_number": 22,
                "source_type": "text",
                "block_id": "block-2",
                "snippet": "Citation from PostgreSQL",
            }
        ]

    def get_document_evidence_batch(self, *, document_ids, chunk_ids):
        self.last_evidence_batch = {
            "document_ids": sorted(document_ids),
            "chunk_ids": sorted(chunk_ids),
        }
        return [
            {
                "document_id": "00000000-0000-0000-0000-000000000002",
                "chunk_id": "chunk-2",
                "page_number": 22,
                "source_type": "text",
                "block_id": "block-2",
                "snippet": "Evidence from PostgreSQL",
                "source_hash": "sha256-2",
            }
        ]


class TrackingReranker:
    def __init__(self, mode: str, events: list[str]):
        self.name = mode
        self._events = events

    def rerank(self, query, candidates):
        del query
        self._events.append(f"rerank:{self.name}")
        return [
            RerankResult(chunk_id=candidates[1].chunk_id, relevance_score=0.95),
            RerankResult(chunk_id=candidates[0].chunk_id, relevance_score=0.5),
        ]


class TimeoutReranker:
    name = "bge"

    def rerank(self, query, candidates):
        del query, candidates
        raise TimeoutError("forced timeout")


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


def _make_contract(*, allowed_document_ids=None, role_id=None):
    if allowed_document_ids is None:
        allowed_document_ids = {AUTHORIZED_DOC_ID}
    return RetrievalContract(
        user_id=UUID("00000000-0000-0000-0000-000000000001"),
        role_id=role_id,
        role_name="admin",
        allowed_document_ids=allowed_document_ids,
        now_utc=datetime.now(timezone.utc),
    )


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
    def __init__(self, *, authorized_ids, role_authorized_ids=None):
        self._authorized_ids = authorized_ids
        self._role_authorized_ids = role_authorized_ids or set()
        self.query_count = 0

    def query(self, column):
        self.query_count += 1
        if self.query_count == 1:
            return FakePgQuery([(doc_id,) for doc_id in self._authorized_ids])
        return FakePgQuery([(doc_id,) for doc_id in self._role_authorized_ids])


class MixedDocumentQdrantService:
    """Returns candidates from both authorized and unauthorized documents."""

    def hybrid_search(self, **kwargs):
        del kwargs
        return {
            "points": [
                {
                    "id": "chunk-leak",
                    "score": 0.99,
                    "payload": {
                        "document_id": str(UNAUTHORIZED_DOC_ID),
                        "chunk_id": "chunk-leak",
                        "content": "Secret policy",
                        "page": 1,
                        "parent_id": "p-leak",
                        "order": 1,
                        "is_active": True,
                    },
                },
                {
                    "id": "chunk-auth",
                    "score": 0.7,
                    "payload": {
                        "document_id": str(AUTHORIZED_DOC_ID),
                        "chunk_id": "chunk-auth",
                        "content": "Allowed policy",
                        "page": 2,
                        "parent_id": "p-auth",
                        "order": 2,
                        "is_active": True,
                    },
                },
            ]
        }


@pytest.mark.parametrize("mode", ["bge", "cohere"])
def test_external_rerankers_only_run_after_authorization(monkeypatch, mode):
    events: list[str] = []
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )

    service = RetrievalService(
        db=object(),
        qdrant_service=DummyQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=TrackingReranker(mode, events),
    )

    def _mock_batch_recheck(*, documents, contract):
        del contract
        events.append("pg_batch_recheck")
        return documents, 0

    monkeypatch.setattr(service, "_apply_pg_batch_authorization", _mock_batch_recheck)

    result = service.search(user=_make_user(), query="policy", top_k=2)

    rerank_index = events.index(f"rerank:{mode}")
    pg_index = events.index("pg_batch_recheck")
    assert rerank_index > pg_index
    assert [item["chunk_id"] for item in result.selected_chunks] == ["chunk-2", "chunk-1"]
    assert [item["normalized_score"] for item in result.selected_chunks] == [1.0, 0.0]
    assert all(item.get("is_fallback") is False for item in result.selected_chunks)

    base_keys = {"chunk_id", "document_id", "content", "page_number", "normalized_score", "is_fallback"}
    assert all(base_keys.issubset(item.keys()) for item in result.selected_chunks)

    chunk_by_id = {item["chunk_id"]: item for item in result.selected_chunks}
    assert chunk_by_id["chunk-2"]["citation"]["snippet"] == "Citation from PostgreSQL"
    assert chunk_by_id["chunk-2"]["evidence"]["snippet"] == "Evidence from PostgreSQL"
    assert "citation" not in chunk_by_id["chunk-1"]
    assert "evidence" not in chunk_by_id["chunk-1"]


def test_reranker_timeout_falls_back_to_original_order(monkeypatch):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )
    service = RetrievalService(
        db=object(),
        qdrant_service=DummyQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=TimeoutReranker(),
    )

    monkeypatch.setattr(service, "_apply_pg_batch_authorization", lambda *, documents, contract: (documents, 0))

    result = service.search(user=_make_user(), query="policy", top_k=2)
    assert [item["chunk_id"] for item in result.selected_chunks] == ["chunk-1", "chunk-2"]
    assert all(item.get("is_fallback") is True for item in result.selected_chunks)
    assert [item["normalized_score"] for item in result.selected_chunks] == [1.0, 0.0]


def test_search_passes_non_empty_sparse_vectors_to_qdrant(monkeypatch):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )
    qdrant = DummyQdrantService()
    service = RetrievalService(
        db=object(),
        qdrant_service=qdrant,
        embedding_service=SparseEmbeddingService(),
        reranker=TimeoutReranker(),
    )
    monkeypatch.setattr(service, "_apply_pg_batch_authorization", lambda *, documents, contract: (documents, 0))

    _ = service.search(user=_make_user(), query="nghi phep", top_k=2)

    assert qdrant.last_kwargs.get("sparse_indices")
    assert qdrant.last_kwargs.get("sparse_values")
    assert len(qdrant.last_kwargs["sparse_indices"]) > 0
    assert len(qdrant.last_kwargs["sparse_values"]) > 0


def test_empty_sparse_vectors_raise_embedding_error(monkeypatch):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )
    service = RetrievalService(
        db=object(),
        qdrant_service=DummyQdrantService(),
        embedding_service=EmptySparseEmbeddingService(),
        reranker=TimeoutReranker(),
    )

    with pytest.raises(RetrievalDependencyError) as exc:
        service.search(user=_make_user(), query="nghi phep", top_k=2)

    assert exc.value.code == "EMBEDDING_ERROR"


def test_search_uses_qdrant_overfetch_limit(monkeypatch):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )
    qdrant = DummyQdrantService()
    service = RetrievalService(
        db=object(),
        qdrant_service=qdrant,
        embedding_service=DummyEmbeddingService(),
        reranker=TimeoutReranker(),
    )
    service.settings.OVERFETCH_MULTIPLIER = 3
    monkeypatch.setattr(service, "_apply_pg_batch_authorization", lambda *, documents, contract: (documents, 0))

    _ = service.search(user=_make_user(), query="policy", top_k=4)
    assert qdrant.last_kwargs.get("limit") == 12


def test_qdrant_failure_raises_dependency_error(monkeypatch):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )

    class BrokenQdrantService:
        def hybrid_search(self, **kwargs):
            del kwargs
            raise RuntimeError("qdrant down")

    service = RetrievalService(
        db=object(),
        qdrant_service=BrokenQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=TimeoutReranker(),
    )
    with pytest.raises(RetrievalDependencyError) as exc:
        service.search(user=_make_user(), query="policy", top_k=2)
    assert exc.value.code == "QDRANT_SEARCH_ERROR"


def test_search_enriches_selected_chunks_with_batch_metadata(monkeypatch):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )
    qdrant = DummyQdrantService()
    service = RetrievalService(
        db=object(),
        qdrant_service=qdrant,
        embedding_service=DummyEmbeddingService(),
        reranker=TrackingReranker("bge", []),
    )
    monkeypatch.setattr(service, "_apply_pg_batch_authorization", lambda *, documents, contract: (documents, 0))

    result = service.search(user=_make_user(), query="policy", top_k=2)
    selected = result.selected_version_cluster["documents"]

    assert qdrant.last_citation_batch["document_ids"] == ["00000000-0000-0000-0000-000000000002"]
    assert qdrant.last_citation_batch["chunk_ids"] == ["chunk-1", "chunk-2"]
    assert qdrant.last_evidence_batch["document_ids"] == ["00000000-0000-0000-0000-000000000002"]
    assert qdrant.last_evidence_batch["chunk_ids"] == ["chunk-1", "chunk-2"]

    assert selected[0]["chunk_id"] == "chunk-2"
    assert selected[0]["citation"]["snippet"] == "Citation from PostgreSQL"
    assert selected[0]["evidence"]["source_hash"] == "sha256-2"
    assert selected[0]["page_number"] == 22


def test_apply_min_max_normalization_scales_scores():
    documents = [{"score": 0.2}, {"score": 0.8}, {"score": 0.5}]
    RetrievalService._apply_min_max_normalization(documents)
    assert documents[0]["normalized_score"] == 0.0
    assert documents[1]["normalized_score"] == 1.0
    assert documents[2]["normalized_score"] == pytest.approx(0.5)


def test_apply_min_max_normalization_equal_scores_default_to_one():
    documents = [{"score": 0.4}, {"score": 0.4}]
    RetrievalService._apply_min_max_normalization(documents)
    assert all(item["normalized_score"] == 1.0 for item in documents)


def test_apply_rank_based_normalization_uses_rank_formula():
    documents = [{"chunk_id": "a"}, {"chunk_id": "b"}, {"chunk_id": "c"}]
    RetrievalService._apply_rank_based_normalization(documents)
    assert documents[0]["normalized_score"] == 1.0
    assert documents[1]["normalized_score"] == 0.5
    assert documents[2]["normalized_score"] == 0.0


def test_apply_pg_batch_authorization_filters_unauthorized_documents():
    service = RetrievalService(
        db=FakePgDb(authorized_ids={AUTHORIZED_DOC_ID}),
        qdrant_service=DummyQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=TimeoutReranker(),
    )
    documents = [
        {"document_id": str(AUTHORIZED_DOC_ID), "chunk_id": "chunk-auth"},
        {"document_id": str(UNAUTHORIZED_DOC_ID), "chunk_id": "chunk-leak"},
    ]

    authorized, pg_deny_count = service._apply_pg_batch_authorization(
        documents=documents,
        contract=_make_contract(allowed_document_ids={AUTHORIZED_DOC_ID, UNAUTHORIZED_DOC_ID}),
    )

    assert pg_deny_count == 1
    assert len(authorized) == 1
    assert authorized[0]["chunk_id"] == "chunk-auth"
    assert all(item["document_id"] != str(UNAUTHORIZED_DOC_ID) for item in authorized)


def test_apply_pg_batch_authorization_zero_leak_when_contract_has_no_allowed_docs():
    service = RetrievalService(
        db=FakePgDb(authorized_ids=set()),
        qdrant_service=DummyQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=TimeoutReranker(),
    )
    documents = [{"document_id": str(AUTHORIZED_DOC_ID), "chunk_id": "chunk-auth"}]

    authorized, pg_deny_count = service._apply_pg_batch_authorization(
        documents=documents,
        contract=_make_contract(allowed_document_ids=set()),
    )

    assert authorized == []
    assert pg_deny_count == 1


def test_search_zero_leak_rbac_negative_drops_unauthorized_qdrant_hits(monkeypatch):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(
            lambda db, user: _make_contract(
                allowed_document_ids={AUTHORIZED_DOC_ID, UNAUTHORIZED_DOC_ID},
            )
        ),
    )
    service = RetrievalService(
        db=FakePgDb(authorized_ids={AUTHORIZED_DOC_ID}),
        qdrant_service=MixedDocumentQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=TimeoutReranker(),
    )

    result = service.search(user=_make_user(), query="policy", top_k=5)

    returned_doc_ids = {item["document_id"] for item in result.selected_chunks}
    returned_chunk_ids = {item["chunk_id"] for item in result.selected_chunks}
    assert str(UNAUTHORIZED_DOC_ID) not in returned_doc_ids
    assert "chunk-leak" not in returned_chunk_ids
    assert returned_chunk_ids == {"chunk-auth"}
    assert result.resolution_reason != "no_authorized_documents"


def test_normalize_point_extracts_document_version_id_from_citation_payload():
    point = {
        "id": "chunk-1",
        "score": 0.9,
        "payload": {
            "content": "Policy excerpt",
            "citation": {
                "document_id": "doc-1",
                "document_version_id": "doc-1-v2",
                "page_number": 3,
            },
        },
    }

    normalized = RetrievalService._normalize_point(point)

    assert normalized["document_id"] == "doc-1"
    assert normalized["document_version_id"] == "doc-1-v2"
    assert normalized["page"] == 3


def test_normalize_point_falls_back_to_top_level_document_version_id():
    point = {
        "id": "chunk-2",
        "score": 0.5,
        "payload": {
            "content": "Another excerpt",
            "document_version_id": "doc-2-v1",
            "citation": {"document_id": "doc-2", "page_number": 1},
        },
    }

    normalized = RetrievalService._normalize_point(point)

    assert normalized["document_version_id"] == "doc-2-v1"


def test_search_returns_empty_when_user_has_no_authorized_documents(monkeypatch):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract(allowed_document_ids=set())),
    )
    service = RetrievalService(
        db=FakePgDb(authorized_ids=set()),
        qdrant_service=MixedDocumentQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=TimeoutReranker(),
    )

    result = service.search(user=_make_user(), query="policy", top_k=5)

    assert result.selected_chunks == []
    assert result.resolution_reason == "no_authorized_documents"


class QueryCapturingReranker:
    def __init__(self):
        self.last_query = ""

    def rerank(self, query, candidates):
        self.last_query = query
        return [
            RerankResult(chunk_id=str(item.chunk_id), relevance_score=float(item.score))
            for item in candidates
        ]


def test_search_applies_asymmetric_normalization_to_embed_inputs(monkeypatch):
    from app.helpers.text_normalize import normalize_for_dense, normalize_for_sparse

    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )
    embedding = TrackingEmbeddingService()
    service = RetrievalService(
        db=object(),
        qdrant_service=DummyQdrantService(),
        embedding_service=embedding,
        reranker=TimeoutReranker(),
    )
    monkeypatch.setattr(service, "_apply_pg_batch_authorization", lambda *, documents, contract: (documents, 0))

    query = "nghỉ phép"
    _ = service.search(user=_make_user(), query=query, top_k=2)

    assert embedding.dense_inputs == [normalize_for_dense(query)]
    assert embedding.sparse_inputs == [normalize_for_sparse(query)]
    assert embedding.dense_inputs != embedding.sparse_inputs


def test_search_passes_dense_normalized_query_to_reranker(monkeypatch):
    from app.helpers.text_normalize import normalize_for_dense

    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )
    reranker = QueryCapturingReranker()
    service = RetrievalService(
        db=object(),
        qdrant_service=DummyQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=reranker,
    )
    monkeypatch.setattr(service, "_apply_pg_batch_authorization", lambda *, documents, contract: (documents, 0))

    query = "nghỉ phép"
    _ = service.search(user=_make_user(), query=query, top_k=2)

    assert reranker.last_query == normalize_for_dense(query)


def test_search_whitespace_only_query_skips_embedding(monkeypatch):
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )
    embedding = TrackingEmbeddingService()
    service = RetrievalService(
        db=object(),
        qdrant_service=DummyQdrantService(),
        embedding_service=embedding,
        reranker=TimeoutReranker(),
    )

    result = service.search(user=_make_user(), query="   \t  ", top_k=5)

    assert embedding.dense_inputs == []
    assert embedding.sparse_inputs == []
    assert result.selected_chunks == []
    assert result.resolution_reason == "empty_query"
