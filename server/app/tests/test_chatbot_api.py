from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

from fastapi.testclient import TestClient

from app.core.chatbot_contract import RetrievalContract
from app.core.retrieval import RetrievalResult
from app.core.version_resolution import VersionResolutionResult
from app.main import app


class DummyRetrievalService:
    def __init__(self, result: RetrievalResult):
        self.result = result

    def search(self, *, user, query: str, top_k: int = 5) -> RetrievalResult:
        return self.result


class DummyRetrievalContractService:
    @staticmethod
    def resolve_retrieval_contract(db, user):
        return RetrievalContract(
            user_id=user.id,
            role_id=user.role_id,
            role_name=user.role,
            allowed_document_ids={UUID(int=2)},
            now_utc=datetime.now(timezone.utc),
        )


def test_chatbot_ask_returns_answer_and_citations(monkeypatch):
    from app.routers import chatbot as chatbot_router

    result = RetrievalResult(
        query="what is the policy",
        contract=RetrievalContract(
            user_id=UUID(int=1),
            role_id=None,
            role_name="admin",
            allowed_document_ids={UUID(int=2)},
            now_utc=datetime.now(timezone.utc),
        ),
        qdrant_filter={},
        role_filter={},
        raw_results={},
        documents=[],
        resolved_documents=[
            {
                "document_id": "doc-1",
                "chunk_id": "chunk-1",
                "content": "Clean context content",
                "page": 1,
                "score": 0.9,
                "parent_id": "p1",
                "order": 1,
                "effective_date": "2025-01-01T00:00:00+00:00",
                "is_active": True,
            }
        ],
        version_resolution=VersionResolutionResult(
            selected_version_key="doc-1:2025-01-01T00:00:00+00:00",
            selected_documents=[
                {
                    "document_id": "doc-1",
                    "chunk_id": "chunk-1",
                    "content": "Clean context content",
                    "page": 1,
                    "score": 0.9,
                    "parent_id": "p1",
                    "order": 1,
                    "effective_date": "2025-01-01T00:00:00+00:00",
                    "is_active": True,
                }
            ],
            resolution_reason="latest_effective_cluster_selected",
            selected_clusters=[{"version_key": "doc-1:2025-01-01T00:00:00+00:00", "documents": []}],
            clean_context="Clean context content",
            cluster_summaries=[],
        ),
        selected_version_cluster={"version_key": "doc-1:2025-01-01T00:00:00+00:00"},
        selected_chunks=[
            {
                "document_id": "doc-1",
                "chunk_id": "chunk-1",
                "content": "Clean context content",
                "page": 1,
                "score": 0.9,
                "parent_id": "p1",
                "order": 1,
                "effective_date": "2025-01-01T00:00:00+00:00",
                "is_active": True,
            }
        ],
        clean_context="Clean context content",
        resolution_reason="latest_effective_cluster_selected",
    )

    monkeypatch.setattr(chatbot_router.ChatbotContractService, "resolve_retrieval_contract", DummyRetrievalContractService.resolve_retrieval_contract)
    monkeypatch.setattr(chatbot_router, "_build_retrieval_service", lambda db, qdrant_service: DummyRetrievalService(result))

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: SimpleNamespace(id=UUID(int=1), role_id=None, role="admin")
    app.dependency_overrides[chatbot_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[chatbot_router.get_db] = lambda: None

    response = client.post("/api/chatbot/ask", json={"message": "what is the policy"})

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "answered"
    assert data["answer"]
    assert data["citations"][0]["chunk_text"] == "Clean context content"
