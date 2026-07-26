from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.core.chatbot_contract import RetrievalContract
from app.core.retrieval import RetrievalDependencyError, RetrievalResult
from app.core.version_resolution import VersionResolutionResult
from app.main import app


@pytest.fixture(autouse=True)
def _clear_dependency_overrides():
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def _make_result(*, chunks: list[dict], resolution_reason: str = "latest_effective_cluster_selected") -> RetrievalResult:
    return RetrievalResult(
        contract=RetrievalContract(
            user_id=UUID(int=1),
            role_id=None,
            role_name="admin",
            allowed_document_ids={UUID(int=2)},
            now_utc=datetime.now(timezone.utc),
        ),
        version_resolution=VersionResolutionResult(
            selected_version_key="doc-1:v1",
            selected_documents=chunks,
            resolution_reason=resolution_reason,
            selected_clusters=[{"version_key": "doc-1:v1", "documents": chunks}],
            clean_context="context",
            cluster_summaries=[],
        ),
        resolved_documents=chunks,
        selected_version_cluster={"version_key": "doc-1:v1", "documents": chunks},
        selected_chunks=chunks,
        clean_context="context",
        resolution_reason=resolution_reason,
    )


class DummyRetrievalService:
    def __init__(self, result: RetrievalResult):
        self.result = result

    def search(self, *, user, query: str, top_k: int = 5) -> RetrievalResult:
        del user, query, top_k
        return self.result


class FailingRetrievalService:
    def search(self, *, user, query: str, top_k: int = 5) -> RetrievalResult:
        del user, query, top_k
        raise RetrievalDependencyError(
            code="QDRANT_SEARCH_ERROR",
            message="Failed to retrieve candidates from vector index.",
        )


def test_retrieve_success_returns_chunks(monkeypatch):
    from app.routers import retrieval as retrieval_router

    result = _make_result(
        chunks=[
            {
                "chunk_id": "chunk-1",
                "document_id": "doc-1",
                "content": "Policy alpha",
                "page_number": 1,
                "normalized_score": 1.0,
                "is_fallback": False,
            },
            {
                "chunk_id": "chunk-2",
                "document_id": "doc-1",
                "content": "Policy beta",
                "page_number": 2,
                "normalized_score": 0.5,
                "is_fallback": False,
            },
        ]
    )
    monkeypatch.setattr(retrieval_router, "_build_retrieval_service", lambda db, qdrant_service: DummyRetrievalService(result))

    client = TestClient(app)
    app.dependency_overrides[retrieval_router.get_current_user] = lambda: SimpleNamespace(id=UUID(int=1), role_id=None, role="admin")
    app.dependency_overrides[retrieval_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[retrieval_router.get_db] = lambda: None

    response = client.post("/api/retrieve", json={"query": "what is policy", "top_k": 2})

    assert response.status_code == 200
    payload = response.json()
    assert payload["query"] == "what is policy"
    assert payload["total"] == 2
    assert payload["chunks"][0]["chunk_id"] == "chunk-1"
    assert payload["chunks"][0]["is_fallback"] is False
    assert payload["chunks"][0]["normalized_score"] == 1.0


def test_retrieve_empty_returns_empty_contract(monkeypatch):
    from app.routers import retrieval as retrieval_router

    result = _make_result(chunks=[], resolution_reason="no_authorized_documents")
    monkeypatch.setattr(retrieval_router, "_build_retrieval_service", lambda db, qdrant_service: DummyRetrievalService(result))

    client = TestClient(app)
    app.dependency_overrides[retrieval_router.get_current_user] = lambda: SimpleNamespace(id=UUID(int=1), role_id=None, role="admin")
    app.dependency_overrides[retrieval_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[retrieval_router.get_db] = lambda: None

    response = client.post("/api/retrieve", json={"query": "not found", "top_k": 5})

    assert response.status_code == 200
    payload = response.json()
    assert payload["query"] == "not found"
    assert payload["total"] == 0
    assert payload["chunks"] == []


def test_retrieve_returns_unauthorized_without_auth_override():
    client = TestClient(app)
    response = client.post("/api/retrieve", json={"query": "policy", "top_k": 2})
    assert response.status_code == 401


def test_retrieve_dependency_error_returns_consistent_error(monkeypatch):
    from app.routers import retrieval as retrieval_router

    monkeypatch.setattr(retrieval_router, "_build_retrieval_service", lambda db, qdrant_service: FailingRetrievalService())

    client = TestClient(app)
    app.dependency_overrides[retrieval_router.get_current_user] = lambda: SimpleNamespace(id=UUID(int=1), role_id=None, role="admin")
    app.dependency_overrides[retrieval_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[retrieval_router.get_db] = lambda: None

    response = client.post("/api/retrieve", json={"query": "policy", "top_k": 2})

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail["code"] == "QDRANT_SEARCH_ERROR"
    assert detail["message"] == "Failed to retrieve candidates from vector index."
    assert detail["details"] == {}


def test_healthz_includes_sparse_embedding_model():
    client = TestClient(app)
    response = client.get("/healthz")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["sparse_embedding_model"] == "Qdrant/bm25"
    assert payload["sparse_model_ready"] is True


def test_healthz_degraded_when_sparse_model_not_ready(monkeypatch):
    monkeypatch.setattr(
        "app.services.embedding_factory.is_sparse_model_ready",
        lambda: False,
    )
    client = TestClient(app)
    response = client.get("/healthz")

    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["sparse_model_ready"] is False


def test_retrieve_fallback_behavior_keeps_success_response(monkeypatch):
    from app.routers import retrieval as retrieval_router

    result = _make_result(
        chunks=[
            {
                "chunk_id": "chunk-1",
                "document_id": "doc-1",
                "content": "Policy alpha",
                "page_number": 1,
                "normalized_score": 1.0,
                "is_fallback": True,
            },
            {
                "chunk_id": "chunk-2",
                "document_id": "doc-1",
                "content": "Policy beta",
                "page_number": 2,
                "normalized_score": 0.0,
                "is_fallback": True,
            },
        ]
    )
    monkeypatch.setattr(retrieval_router, "_build_retrieval_service", lambda db, qdrant_service: DummyRetrievalService(result))

    client = TestClient(app)
    app.dependency_overrides[retrieval_router.get_current_user] = lambda: SimpleNamespace(id=UUID(int=1), role_id=None, role="admin")
    app.dependency_overrides[retrieval_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[retrieval_router.get_db] = lambda: None

    response = client.post("/api/retrieve", json={"query": "policy fallback", "top_k": 2})

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 2
    assert all(item["is_fallback"] is True for item in payload["chunks"])

