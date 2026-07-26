from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from app.core.chatbot_flow import ChatGraphDeps, ChatbotFlowBuilder
from app.core.chatbot_contract import RetrievalContract
from app.core.retrieval import RetrievalResult
from app.core.langgraph_flow import NodeState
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


def test_answer_uses_clean_context_and_falls_back_when_missing(monkeypatch):
    result = RetrievalResult(
        contract=_make_contract(),
        resolved_documents=[
            {
                "document_id": "doc-1",
                "chunk_id": "chunk-1",
                "content": "Clean context content",
                "page_number": 1,
                "normalized_score": 0.9,
                "is_fallback": False,
            }
        ],
        version_resolution=VersionResolutionResult(
            selected_version_key="doc-1:2025-01-01T00:00:00+00:00",
            selected_documents=[
                {
                    "document_id": "doc-1",
                    "chunk_id": "chunk-1",
                    "content": "Clean context content",
                    "page_number": 1,
                    "normalized_score": 0.9,
                    "is_fallback": False,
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
                "page_number": 1,
                "normalized_score": 0.9,
                "is_fallback": False,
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

    from app.core import chatbot_flow as chatbot_flow_module
    monkeypatch.setattr(chatbot_flow_module, "gemini_generate_content", lambda **_: "Grounded answer [1]")
    answered = builder._answer(state)
    assert answered["status"] == "success"
    assert answered["answer"]
    assert answered["citations"][0]["chunk_text"] == "Clean context content"

    state["clean_context"] = ""
    state["selected_chunks"] = []
    state["retrieved_docs"] = []
    fallback = builder._answer(state)
    assert fallback["status"] == "abstain"
    assert fallback["abstain_reason"] == "no_context"


def test_rewrite_uses_llm_prompt_output(monkeypatch):
    result = RetrievalResult(
        contract=_make_contract(),
        resolved_documents=[],
        version_resolution=VersionResolutionResult(
            selected_version_key="",
            selected_documents=[],
            resolution_reason="no_documents",
            selected_clusters=[],
            clean_context="",
            cluster_summaries=[],
        ),
        selected_version_cluster={},
        selected_chunks=[],
        clean_context="",
        resolution_reason="no_documents",
    )

    builder = ChatbotFlowBuilder(
        ChatGraphDeps(
            retrieval_service=DummyRetrievalService(result),
            user_resolver=lambda state: _make_user(),
            answer_builder=None,
        )
    )

    from app.services import gemini_client as gc_module

    monkeypatch.setattr(
        gc_module,
        "gemini_generate_content",
        lambda **_: "What is the current leave policy for analysts?",
    )
    rewritten = builder._rewrite(
        {
            "contextualized_query": "wht leave polciy analyst",
            "current_query": "wht leave polciy analyst",
        }
    )
    assert rewritten["rewritten_query"] == "What is the current leave policy for analysts?"
    assert rewritten["status"] == "query_rewritten"
    assert rewritten["node_state"] == "retrieval"


def test_low_confidence_grades_to_abstain_after_retry_budget():
    result = RetrievalResult(
        contract=_make_contract(),
        resolved_documents=[],
        version_resolution=VersionResolutionResult(
            selected_version_key="",
            selected_documents=[],
            resolution_reason="no_documents",
            selected_clusters=[],
            clean_context="",
            cluster_summaries=[],
        ),
        selected_version_cluster={},
        selected_chunks=[],
        clean_context="",
        resolution_reason="no_documents",
    )
    builder = ChatbotFlowBuilder(
        ChatGraphDeps(
            retrieval_service=DummyRetrievalService(result),
            user_resolver=lambda state: _make_user(),
            answer_builder=None,
        )
    )

    state = {
        "selected_chunks": [
            {
                "document_id": "doc-1",
                "chunk_id": "chunk-1",
                "content": "short context",
                "normalized_score": 0.01,
                "is_fallback": False,
            }
        ],
        "retry_count": 3,
    }
    graded = builder._grade(state)
    assert graded["grade"] == "no"
    assert graded["answer_metadata"]["reason"] == "low_confidence"

    next_node = builder._route_after_grade(graded)
    assert next_node == NodeState.FALLBACK_ANSWER.value

    fallback_state = builder._fallback(graded)
    assert fallback_state["status"] == "abstain"
    assert fallback_state["abstain_reason"] == "low_confidence"


def test_answer_propagates_block_id_and_version_into_citations(monkeypatch):
    """4.1b — block_id is lifted from nested retrieval citation metadata and
    document_version_id is carried through (null when ingestion omits it)."""
    chunk = {
        "document_id": "doc-1",
        "chunk_id": "chunk-1",
        "content": "Clean context content",
        "page_number": 2,
        "normalized_score": 0.9,
        "is_fallback": False,
        "source_title": "Policy Handbook",
        "citation": {"block_id": "block-42"},
    }
    result = RetrievalResult(
        contract=_make_contract(),
        resolved_documents=[chunk],
        version_resolution=VersionResolutionResult(
            selected_version_key="doc-1:v1",
            selected_documents=[chunk],
            resolution_reason="latest_effective_cluster_selected",
            selected_clusters=[{"version_key": "doc-1:v1", "documents": []}],
            clean_context="Clean context content",
            cluster_summaries=[],
        ),
        selected_version_cluster={"version_key": "doc-1:v1"},
        selected_chunks=[chunk],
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

    from app.core import chatbot_flow as chatbot_flow_module

    monkeypatch.setattr(chatbot_flow_module, "gemini_generate_content", lambda **_: "Grounded answer [1]")
    state = builder._retrieval({"current_query": "what is the policy"})
    answered = builder._answer(state)

    citation = answered["citations"][0]
    assert citation["block_id"] == "block-42"
    # document_version_id is present in the dict even when retrieval omits it
    assert "document_version_id" in citation
    assert citation["document_version_id"] is None
