from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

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


def _force_retrieve_router(monkeypatch) -> None:
    """Make the intent router deterministic so contract tests don't depend on a
    live Gemini classification call (which would otherwise route vague queries
    like 'what is the policy' to clarification)."""
    from app.core import langgraph_flow as langgraph_flow_module

    monkeypatch.setattr(
        langgraph_flow_module,
        "_classify_query_with_llm",
        lambda query, *, history_turns=None: {
            "action": "retrieve",
            "confidence": 0.9,
            "language": "en",
            "reason": "test_forced_retrieve",
        },
    )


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
    from app.core import chatbot_flow as chatbot_flow_module

    result = RetrievalResult(
        contract=RetrievalContract(
            user_id=UUID(int=1),
            role_id=None,
            role_name="admin",
            allowed_document_ids={UUID(int=2)},
            now_utc=datetime.now(timezone.utc),
        ),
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
                    "source_title": "Policy Handbook",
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
                "source_title": "Policy Handbook",
            }
        ],
        clean_context="Clean context content",
        resolution_reason="latest_effective_cluster_selected",
    )

    monkeypatch.setattr(chatbot_router.ChatbotContractService, "resolve_retrieval_contract", DummyRetrievalContractService.resolve_retrieval_contract)
    monkeypatch.setattr(chatbot_router, "_build_retrieval_service", lambda db, qdrant_service: DummyRetrievalService(result))
    monkeypatch.setattr(chatbot_flow_module, "gemini_generate_content", lambda **_: "Grounded answer [1]")
    _force_retrieve_router(monkeypatch)

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: SimpleNamespace(id=UUID(int=1), role_id=None, role="admin")
    app.dependency_overrides[chatbot_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[chatbot_router.get_db] = lambda: None

    response = client.post("/api/chatbot/ask", json={"message": "what is the policy"})

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert data["answer"]
    assert UUID(data["thread_id"])
    assert data["retrieved_chunks"][0]["chunk_id"] == "chunk-1"
    assert data["citations"][0]["snippet"] == "Clean context content"
    assert data["citations"][0]["source_title"] == "Policy Handbook"


def test_chatbot_ask_returns_partial_success_when_generation_fails(monkeypatch):
    from app.routers import chatbot as chatbot_router
    from app.core import chatbot_flow as chatbot_flow_module

    result = RetrievalResult(
        contract=RetrievalContract(
            user_id=UUID(int=1),
            role_id=None,
            role_name="admin",
            allowed_document_ids={UUID(int=2)},
            now_utc=datetime.now(timezone.utc),
        ),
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
                    "source_title": "Policy Handbook",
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
                "source_title": "Policy Handbook",
            }
        ],
        clean_context="Clean context content",
        resolution_reason="latest_effective_cluster_selected",
    )

    monkeypatch.setattr(
        chatbot_router.ChatbotContractService,
        "resolve_retrieval_contract",
        DummyRetrievalContractService.resolve_retrieval_contract,
    )
    monkeypatch.setattr(
        chatbot_router,
        "_build_retrieval_service",
        lambda db, qdrant_service: DummyRetrievalService(result),
    )

    def _raise_generation_error(**_kwargs):
        raise RuntimeError("generation down")

    monkeypatch.setattr(chatbot_flow_module, "gemini_generate_content", _raise_generation_error)
    _force_retrieve_router(monkeypatch)

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: SimpleNamespace(
        id=UUID(int=1), role_id=None, role="admin"
    )
    app.dependency_overrides[chatbot_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[chatbot_router.get_db] = lambda: None

    response = client.post("/api/chatbot/ask", json={"message": "what is the policy"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "partial_success"
    assert data["partial_success"] is True
    assert data["answer"] is None
    assert data["retrieved_chunks"][0]["chunk_id"] == "chunk-1"
    assert data["error"]["code"] == "LLM_GENERATION_FAILED"


def _make_success_result() -> RetrievalResult:
    return RetrievalResult(
        contract=RetrievalContract(
            user_id=UUID(int=1),
            role_id=None,
            role_name="admin",
            allowed_document_ids={UUID(int=2)},
            now_utc=datetime.now(timezone.utc),
        ),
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
            selected_version_key="doc-1:v1",
            selected_documents=[
                {
                    "document_id": "doc-1",
                    "chunk_id": "chunk-1",
                    "content": "Clean context content",
                    "page_number": 1,
                    "normalized_score": 0.9,
                    "is_fallback": False,
                    "source_title": "Policy Handbook",
                }
            ],
            resolution_reason="latest_effective_cluster_selected",
            selected_clusters=[{"version_key": "doc-1:v1", "documents": []}],
            clean_context="Clean context content",
            cluster_summaries=[],
        ),
        selected_version_cluster={"version_key": "doc-1:v1"},
        selected_chunks=[
            {
                "document_id": "doc-1",
                "chunk_id": "chunk-1",
                "content": "Clean context content",
                "page_number": 1,
                "normalized_score": 0.9,
                "is_fallback": False,
                "source_title": "Policy Handbook",
            }
        ],
        clean_context="Clean context content",
        resolution_reason="latest_effective_cluster_selected",
    )


def test_chatbot_ask_streams_sse_tokens(monkeypatch):
    from app.routers import chatbot as chatbot_router

    result = _make_success_result()
    monkeypatch.setattr(
        chatbot_router.ChatbotContractService,
        "resolve_retrieval_contract",
        DummyRetrievalContractService.resolve_retrieval_contract,
    )
    monkeypatch.setattr(
        chatbot_router,
        "_build_retrieval_service",
        lambda db, qdrant_service: DummyRetrievalService(result),
    )

    def _fake_stream(**_kwargs):
        yield "Grounded "
        yield "answer [1]"

    monkeypatch.setattr(chatbot_router, "gemini_stream_generate_content", _fake_stream)
    _force_retrieve_router(monkeypatch)

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: SimpleNamespace(
        id=UUID(int=1), role_id=None, role="admin"
    )
    app.dependency_overrides[chatbot_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[chatbot_router.get_db] = lambda: None

    response = client.post("/api/chatbot/ask", json={"message": "what is the policy", "stream": True})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text
    assert "event: phase" in body
    assert "event: metadata" in body
    assert "event: token" in body
    assert "event: done" in body
    assert "Grounded " in body
    assert '"status": "success"' in body


def test_chatbot_ask_reuses_thread_id(monkeypatch):
    from app.routers import chatbot as chatbot_router
    from app.core import chatbot_flow as chatbot_flow_module

    result = _make_success_result()
    thread_id = str(uuid4())
    monkeypatch.setattr(
        chatbot_router.ChatbotContractService,
        "resolve_retrieval_contract",
        DummyRetrievalContractService.resolve_retrieval_contract,
    )
    monkeypatch.setattr(
        chatbot_router,
        "_build_retrieval_service",
        lambda db, qdrant_service: DummyRetrievalService(result),
    )
    monkeypatch.setattr(chatbot_router, "_resolve_thread_id", lambda **_: thread_id)
    monkeypatch.setattr(chatbot_flow_module, "gemini_generate_content", lambda **_: "Grounded answer [1]")
    _force_retrieve_router(monkeypatch)

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: SimpleNamespace(
        id=UUID(int=1), role_id=None, role="admin"
    )
    app.dependency_overrides[chatbot_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[chatbot_router.get_db] = lambda: None

    response = client.post(
        "/api/chatbot/ask", json={"message": "follow up question", "thread_id": thread_id}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["thread_id"] == thread_id


def _setup_stream_client(monkeypatch, stream_fn):
    from app.routers import chatbot as chatbot_router

    result = _make_success_result()
    monkeypatch.setattr(
        chatbot_router.ChatbotContractService,
        "resolve_retrieval_contract",
        DummyRetrievalContractService.resolve_retrieval_contract,
    )
    monkeypatch.setattr(
        chatbot_router,
        "_build_retrieval_service",
        lambda db, qdrant_service: DummyRetrievalService(result),
    )
    monkeypatch.setattr(chatbot_router, "gemini_stream_generate_content", stream_fn)
    _force_retrieve_router(monkeypatch)

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: SimpleNamespace(
        id=UUID(int=1), role_id=None, role="admin"
    )
    app.dependency_overrides[chatbot_router.get_qdrant_service] = lambda: None
    app.dependency_overrides[chatbot_router.get_db] = lambda: None
    return client


def _parse_sse_events(body: str) -> list[tuple[str, dict]]:
    import json

    events: list[tuple[str, dict]] = []
    for block in body.split("\n\n"):
        if not block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        if not data_lines:
            continue
        events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_chatbot_stream_error_quota_exhausted(monkeypatch):
    from app.services.gemini_client import GeminiQuotaError

    def _raise_quota(**_kwargs):
        raise GeminiQuotaError("credits are depleted")
        yield  # pragma: no cover — make this a generator

    client = _setup_stream_client(monkeypatch, _raise_quota)
    response = client.post("/api/chatbot/ask", json={"message": "what is the policy", "stream": True})
    assert response.status_code == 200
    events = _parse_sse_events(response.text)
    event_names = [name for name, _ in events]
    assert "error" in event_names
    assert event_names[-1] == "done"
    error_payload = next(data for name, data in events if name == "error")
    assert error_payload["error"]["code"] == "LLM_QUOTA_EXHAUSTED"
    done_payload = next(data for name, data in events if name == "done")
    assert done_payload["status"] == "partial_success"
    assert done_payload["partial_success"] is True


def test_chatbot_stream_error_timeout(monkeypatch):
    import requests

    def _raise_timeout(**_kwargs):
        raise requests.exceptions.Timeout("stream timed out")
        yield  # pragma: no cover

    client = _setup_stream_client(monkeypatch, _raise_timeout)
    response = client.post("/api/chatbot/ask", json={"message": "what is the policy", "stream": True})
    assert response.status_code == 200
    events = _parse_sse_events(response.text)
    assert events[-1][0] == "done"
    error_payload = next(data for name, data in events if name == "error")
    assert error_payload["error"]["code"] == "LLM_STREAM_TIMEOUT"


def test_chatbot_stream_error_generation_failed(monkeypatch):
    def _raise_generic(**_kwargs):
        raise RuntimeError("model blew up")
        yield  # pragma: no cover

    client = _setup_stream_client(monkeypatch, _raise_generic)
    response = client.post("/api/chatbot/ask", json={"message": "what is the policy", "stream": True})
    assert response.status_code == 200
    events = _parse_sse_events(response.text)
    assert events[-1][0] == "done"
    error_payload = next(data for name, data in events if name == "error")
    assert error_payload["error"]["code"] == "LLM_GENERATION_FAILED"
    done_payload = events[-1][1]
    assert done_payload["status"] == "partial_success"
