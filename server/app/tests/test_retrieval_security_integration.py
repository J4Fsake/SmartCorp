"""HTTP-level security integration tests for retrieval pipeline ordering.

Uses ``responses`` to intercept outbound Cohere rerank calls. Python-layer mocks
cannot catch authorization bypasses in the real ``requests`` path or ordering
bugs under concurrent load.
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from uuid import UUID

import pytest
import responses

from app.core.chatbot_contract import ChatbotContractService, RetrievalContract
from app.core.retrieval import RetrievalService
from app.services.reranker.core import BoundedReranker, CohereReranker

AUTHORIZED_DOC_ID = UUID("00000000-0000-0000-0000-000000000002")
UNAUTHORIZED_DOC_ID = UUID("00000000-0000-0000-0000-000000000099")

AUTHORIZED_CONTENT = "Allowed policy content for integration test"
UNAUTHORIZED_CONTENT = "Secret policy content must never reach Cohere"

CONTENT_TO_DOCUMENT_ID = {
    AUTHORIZED_CONTENT: str(AUTHORIZED_DOC_ID),
    UNAUTHORIZED_CONTENT: str(UNAUTHORIZED_DOC_ID),
}

COHERE_RERANK_URL = "https://api.cohere.com/v2/rerank"


class DummyEmbeddingService:
    def embed_dense(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    def embed_sparse(self, texts):
        return [
            type("Sparse", (), {"indices": [0, 1], "values": [0.5, 0.3]})()
            for _ in texts
        ]


class MixedDocumentQdrantService:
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
                        "content": UNAUTHORIZED_CONTENT,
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
                        "content": AUTHORIZED_CONTENT,
                        "page": 2,
                        "parent_id": "p-auth",
                        "order": 2,
                        "is_active": True,
                    },
                },
            ]
        }


class TrackingPgQuery:
    def __init__(self, rows, *, on_all):
        self._rows = rows
        self._on_all = on_all

    def filter(self, *args, **kwargs):
        return self

    def join(self, *args, **kwargs):
        return self

    def all(self):
        self._on_all()
        return self._rows


class _PgThreadState:
    __slots__ = ("pg_completed", "query_invocations")

    def __init__(self) -> None:
        self.pg_completed = threading.Event()
        self.query_invocations = 0


class TrackingFakePgDb:
    """Records PG batch completion per thread before returning authorized ids."""

    def __init__(self, *, authorized_ids: set[UUID]):
        self._authorized_ids = authorized_ids
        self._thread_state = threading.local()

    def _state(self) -> _PgThreadState:
        state = getattr(self._thread_state, "state", None)
        if state is None:
            state = _PgThreadState()
            self._thread_state.state = state
        return state

    @property
    def pg_completed(self) -> threading.Event:
        return self._state().pg_completed

    @property
    def query_invocations(self) -> int:
        return self._state().query_invocations

    def query(self, column):
        del column
        state = self._state()
        rows = [(doc_id,) for doc_id in self._authorized_ids]

        def _mark_pg_completed() -> None:
            state.query_invocations += 1
            state.pg_completed.set()

        return TrackingPgQuery(rows, on_all=_mark_pg_completed)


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


def _make_contract(*, allowed_document_ids: set[UUID] | None = None) -> RetrievalContract:
    if allowed_document_ids is None:
        allowed_document_ids = {AUTHORIZED_DOC_ID, UNAUTHORIZED_DOC_ID}
    return RetrievalContract(
        user_id=UUID("00000000-0000-0000-0000-000000000001"),
        role_id=None,
        role_name="admin",
        allowed_document_ids=allowed_document_ids,
        now_utc=datetime.now(timezone.utc),
    )


def _build_cohere_reranker() -> BoundedReranker:
    return BoundedReranker(
        CohereReranker(
            api_key="integration-test-key",
            model="rerank-v3.5",
            timeout_seconds=5.0,
            connect_timeout_seconds=1.0,
        ),
        timeout_seconds=5.0,
        max_concurrency=8,
    )


def _cohere_success_response(*, document_count: int) -> str:
    results = [
        {"index": index, "relevance_score": 1.0 - (index * 0.1)}
        for index in range(document_count)
    ]
    return json.dumps({"results": results})


def _assert_cohere_payload_authorized(
    *,
    request_body: bytes,
    pg_db: TrackingFakePgDb,
    authorized_document_ids: set[str],
) -> None:
    assert pg_db.pg_completed.is_set(), "Cohere rerank called before PG batch authorization completed"
    assert pg_db.query_invocations >= 1, "PostgreSQL batch query was not executed"

    payload = json.loads(request_body.decode("utf-8"))
    documents = payload.get("documents", [])
    assert isinstance(documents, list)

    for text in documents:
        assert text != UNAUTHORIZED_CONTENT, "Unauthorized chunk content leaked to Cohere rerank API"
        doc_id = CONTENT_TO_DOCUMENT_ID.get(str(text))
        assert doc_id is not None, f"Unexpected document text in Cohere payload: {text!r}"
        assert doc_id in authorized_document_ids, (
            f"document_id {doc_id} in Cohere payload was not PG-authorized"
        )


@responses.activate
def test_cohere_http_payload_excludes_unauthorized_documents(monkeypatch):
    """11.2: intercept real Cohere HTTP and verify PG-approved docs only."""
    pg_db = TrackingFakePgDb(authorized_ids={AUTHORIZED_DOC_ID})
    authorized_doc_ids = {str(AUTHORIZED_DOC_ID)}
    intercepted: list[bytes] = []

    def cohere_callback(request):
        intercepted.append(request.body)
        body = json.loads(request.body.decode("utf-8"))
        _assert_cohere_payload_authorized(
            request_body=request.body,
            pg_db=pg_db,
            authorized_document_ids=authorized_doc_ids,
        )
        return (200, {}, _cohere_success_response(document_count=len(body.get("documents", []))))

    responses.add_callback(
        responses.POST,
        COHERE_RERANK_URL,
        callback=cohere_callback,
        content_type="application/json",
    )

    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )

    service = RetrievalService(
        db=pg_db,
        qdrant_service=MixedDocumentQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=_build_cohere_reranker(),
    )

    result = service.search(user=_make_user(), query="policy", top_k=5)

    assert len(intercepted) == 1
    returned_doc_ids = {item["document_id"] for item in result.selected_chunks}
    assert str(UNAUTHORIZED_DOC_ID) not in returned_doc_ids
    assert pg_db.query_invocations >= 1


@responses.activate
def test_concurrent_cohere_calls_never_precede_pg_authorization(monkeypatch):
    """11.2: under concurrent retrieval, each Cohere call follows PG re-check."""
    pg_db = TrackingFakePgDb(authorized_ids={AUTHORIZED_DOC_ID})
    authorized_doc_ids = {str(AUTHORIZED_DOC_ID)}
    cohere_call_count = 0
    cohere_lock = threading.Lock()

    def cohere_callback(request):
        nonlocal cohere_call_count
        _assert_cohere_payload_authorized(
            request_body=request.body,
            pg_db=pg_db,
            authorized_document_ids=authorized_doc_ids,
        )
        with cohere_lock:
            cohere_call_count += 1
        body = json.loads(request.body.decode("utf-8"))
        return (200, {}, _cohere_success_response(document_count=len(body.get("documents", []))))

    responses.add_callback(
        responses.POST,
        COHERE_RERANK_URL,
        callback=cohere_callback,
        content_type="application/json",
    )

    monkeypatch.setattr(
        ChatbotContractService,
        "resolve_retrieval_contract",
        staticmethod(lambda db, user: _make_contract()),
    )

    service = RetrievalService(
        db=pg_db,
        qdrant_service=MixedDocumentQdrantService(),
        embedding_service=DummyEmbeddingService(),
        reranker=_build_cohere_reranker(),
    )

    def _run_search():
        return service.search(user=_make_user(), query="concurrent policy", top_k=5)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_run_search) for _ in range(8)]
        results = [future.result() for future in as_completed(futures)]

    assert cohere_call_count == 8
    for result in results:
        returned_doc_ids = {item["document_id"] for item in result.selected_chunks}
        assert str(UNAUTHORIZED_DOC_ID) not in returned_doc_ids
