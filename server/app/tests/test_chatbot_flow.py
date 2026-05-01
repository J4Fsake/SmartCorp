from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from app.core.chatbot_flow import ChatGraphDeps, ChatbotFlowBuilder
from app.core.chatbot_contract import RetrievalContract
from app.core.retrieval import RetrievalResult
from app.core.version_resolution import VersionResolutionResult
from app.model.user import User


@dataclass
class DummyRetrievalService:
    result: RetrievalResult

    def search(self, *, user: User, query: str, top_k: int = 5) -> RetrievalResult:
        return self.result


def _make_user() -> User:
    return User(id=UUID(int=1), role_id=None, role="admin")


def _make_contract() -> RetrievalContract:
    return RetrievalContract(
        user_id=UUID(int=1),
        role_id=None,
        role_name="admin",
        allowed_document_ids={UUID(int=2)},
        now_utc=datetime.now(timezone.utc),
    )


def test_answer_uses_clean_context_and_falls_back_when_missing():
    result = RetrievalResult(
        query="what is the policy",
        contract=_make_contract(),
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

    builder = ChatbotFlowBuilder(
        ChatGraphDeps(
            retrieval_service=DummyRetrievalService(result),
            user_resolver=lambda state: _make_user(),
            answer_builder=None,
        )
    )

    state = builder._retrieval({"current_query": "what is the policy"})
    assert state["clean_context"] == "Clean context content"
    assert state["resolution_reason"] == "latest_effective_cluster_selected"

    answered = builder._answer(state)
    assert answered["status"] == "answered"
    assert answered["answer"]
    assert "Resolution reason" not in answered["answer"]
    assert answered["citations"][0]["chunk_text"] == "Clean context content"

    state["clean_context"] = ""
    fallback = builder._answer(state)
    assert fallback["status"] == "fallback_answered"
    assert "Resolution reason" in fallback["answer"]
