"""Regression tests for the document allowlist push-down (SmartCope-2bu).

Root cause covered: previously Qdrant hybrid_search was never scoped to the
caller's authorized documents, so it returned globally-similar chunks and the
PostgreSQL re-check denied all of them (pg_deny_count=N, chunks=[]) when the
authorized documents were a minority of the role-tagged corpus. These tests
assert the contract's allowed_document_ids are pushed into hybrid_search.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from app.core.chatbot_contract import ChatbotContractService, RetrievalContract
from app.core.retrieval import RetrievalService

AUTHORIZED_DOC_ID = UUID("00000000-0000-0000-0000-000000000002")


class DummyEmbeddingService:
    def embed_dense(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    def embed_sparse(self, texts):
        return [
            type("Sparse", (), {"indices": [0, 1], "values": [0.5, 0.3]})()
            for _ in texts
        ]


class RecordingQdrantService:
    """Captures the kwargs passed to hybrid_search; returns no points."""

    def __init__(self):
        self.calls: list[dict] = []

    def hybrid_search(self, **kwargs):
        self.calls.append(kwargs)
        return {"points": []}


class _NullQuery:
    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def all(self):
        return []


class FakePgDb:
    def query(self, *args, **kwargs):
        return _NullQuery()


class _Row:
    """Mimics sqlalchemy.engine.row.Row: indexable but NOT a tuple subclass."""

    __slots__ = ("_data",)

    def __init__(self, *values):
        self._data = values

    def __getitem__(self, index):
        return self._data[index]


class _RowQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows


class RowReturningPgDb:
    """Returns Row objects (not tuples), as SQLAlchemy 2.0 does."""

    def __init__(self, authorized_ids):
        self._rows = [_Row(doc_id) for doc_id in authorized_ids]

    def query(self, *args, **kwargs):
        return _RowQuery(self._rows)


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


def _make_contract(allowed_document_ids: set[UUID]) -> RetrievalContract:
    return RetrievalContract(
        user_id=UUID("00000000-0000-0000-0000-000000000001"),
        role_id=None,
        role_name="admin",
        allowed_document_ids=allowed_document_ids,
        now_utc=datetime.now(timezone.utc),
    )


def test_allowed_document_ids_pushed_into_hybrid_search(monkeypatch):
    """The contract's allowed_document_ids MUST reach Qdrant as document_ids."""
    qdrant = RecordingQdrantService()
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract({AUTHORIZED_DOC_ID})),
    )

    service = RetrievalService(
        db=FakePgDb(),
        qdrant_service=qdrant,
        embedding_service=DummyEmbeddingService(),
        reranker=None,
    )

    service.search(user=_make_user(), query="policy", top_k=5)

    assert len(qdrant.calls) == 1
    pushed = qdrant.calls[0].get("document_ids")
    assert pushed == [str(AUTHORIZED_DOC_ID)]


def test_empty_authorized_set_short_circuits_without_qdrant(monkeypatch):
    """An empty allowlist MUST NOT call Qdrant and MUST return zero chunks."""
    qdrant = RecordingQdrantService()
    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract(set())),
    )

    service = RetrievalService(
        db=FakePgDb(),
        qdrant_service=qdrant,
        embedding_service=DummyEmbeddingService(),
        reranker=None,
    )

    result = service.search(user=_make_user(), query="policy", top_k=5)

    assert qdrant.calls == []
    assert result.selected_chunks == []


def test_pg_authorization_keeps_doc_when_db_returns_row_objects():
    """Regression (SmartCope-2bu): SQLAlchemy 2.0 returns Row, not tuple.

    `isinstance(Row, tuple)` is False, so the old guard stored whole Row objects
    in the authorized set and `UUID in {Row}` always failed -> every doc denied.
    """
    service = RetrievalService(
        db=RowReturningPgDb(authorized_ids={AUTHORIZED_DOC_ID}),
        qdrant_service=RecordingQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=None,
    )

    documents = [{"document_id": str(AUTHORIZED_DOC_ID), "chunk_id": "c1", "content": "x"}]
    contract = _make_contract({AUTHORIZED_DOC_ID})
    contract.role_id = None  # base query path only

    authorized, deny = service._apply_pg_batch_authorization(
        documents=documents,
        contract=contract,
    )

    assert deny == 0
    assert len(authorized) == 1
    assert authorized[0]["document_id"] == str(AUTHORIZED_DOC_ID)

