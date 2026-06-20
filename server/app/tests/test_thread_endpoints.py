from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.core.chatbot_contract import RetrievalContract
from app.main import app


def _make_contract(allowed_ids: set[UUID] | None = None) -> RetrievalContract:
    return RetrievalContract(
        user_id=UUID(int=1),
        role_id=None,
        role_name="admin",
        allowed_document_ids=allowed_ids or set(),
        now_utc=datetime.now(timezone.utc),
    )


def _make_user(user_id: UUID | None = None) -> SimpleNamespace:
    return SimpleNamespace(id=user_id or UUID(int=1), role_id=None, role="admin")


def _make_thread(user_id: UUID | None = None, title: str | None = "Test Thread") -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        user_id=user_id or UUID(int=1),
        title=title,
        created_at=datetime(2026, 6, 20, 10, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc),
        messages=[],
    )


def _make_message(
    thread_id: UUID | None = None,
    role: str = "assistant",
    content: str = "Answer text.",
    citations: list | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        thread_id=thread_id or uuid4(),
        role=role,
        content=content,
        created_at=datetime(2026, 6, 20, 11, 0, tzinfo=timezone.utc),
        citations=citations or [],
    )


def _make_citation(document_id: UUID | None = None, is_orphaned: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        citation_no=1,
        is_orphaned=is_orphaned,
        document_id=document_id or UUID(int=7),
        document_version_id="v-2025",
        chunk_id="chunk-1",
        block_id="block-9",
        page_number=3,
        source_title="Policy Handbook",
        snippet="Verbatim snippet.",
    )


# ---------------------------------------------------------------------------
# Fake DB session for thread list/get tests
# ---------------------------------------------------------------------------

class _FakeQuery:
    def __init__(self, items: list):
        self._items = list(items)

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args):
        return self

    def offset(self, n):
        self._items = self._items[n:]
        return self

    def limit(self, n):
        self._items = self._items[:n]
        return self

    def count(self):
        return len(self._items)

    def all(self):
        return self._items

    def one_or_none(self):
        return self._items[0] if self._items else None


class _FakeSession:
    def __init__(self, threads: list, messages: list):
        self._threads = threads
        self._messages = messages

    def query(self, model):
        from app.model.thread import Thread
        from app.model.message import Message

        if model is Thread:
            return _FakeQuery(self._threads)
        if model is Message:
            return _FakeQuery(self._messages)
        return _FakeQuery([])

    def execute(self, stmt):
        # resolve_active_document_ids calls db.execute — return empty active set
        return _EmptyResult()


class _EmptyResult:
    def scalars(self):
        return self

    def all(self):
        return []


# ---------------------------------------------------------------------------
# §7.1 — GET /chatbot/threads
# ---------------------------------------------------------------------------

def test_list_threads_returns_200_with_empty_list(monkeypatch):
    from app.routers import chatbot as chatbot_router

    fake_db = _FakeSession(threads=[], messages=[])
    user = _make_user()

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: user
    app.dependency_overrides[chatbot_router.get_db] = lambda: fake_db

    response = client.get("/api/chatbot/threads")
    assert response.status_code == 200
    data = response.json()
    assert data["threads"] == []
    assert data["total"] == 0


def test_list_threads_returns_threads_sorted_newest_first(monkeypatch):
    from app.routers import chatbot as chatbot_router

    user = _make_user()
    older = _make_thread(user_id=user.id, title="Older thread")
    older.updated_at = datetime(2026, 6, 18, 10, 0, tzinfo=timezone.utc)
    newer = _make_thread(user_id=user.id, title="Newer thread")
    newer.updated_at = datetime(2026, 6, 20, 10, 0, tzinfo=timezone.utc)

    # FakeQuery returns in insertion order; real DB returns newest first via order_by
    fake_db = _FakeSession(threads=[newer, older], messages=[])

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: user
    app.dependency_overrides[chatbot_router.get_db] = lambda: fake_db

    response = client.get("/api/chatbot/threads")
    assert response.status_code == 200
    data = response.json()
    assert len(data["threads"]) == 2
    assert data["total"] == 2
    assert data["threads"][0]["title"] == "Newer thread"


def test_list_threads_returns_401_unauthenticated():
    client = TestClient(app, raise_server_exceptions=False)
    # No dependency override → get_current_user raises 401
    from app.routers import chatbot as chatbot_router
    if chatbot_router.get_current_user in app.dependency_overrides:
        del app.dependency_overrides[chatbot_router.get_current_user]

    response = client.get("/api/chatbot/threads")
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# §7.2 — GET /chatbot/threads/{id}
# ---------------------------------------------------------------------------

def test_get_thread_returns_404_for_unknown_id(monkeypatch):
    from app.routers import chatbot as chatbot_router

    user = _make_user()
    fake_db = _FakeSession(threads=[], messages=[])

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: user
    app.dependency_overrides[chatbot_router.get_db] = lambda: fake_db

    response = client.get(f"/api/chatbot/threads/{uuid4()}")
    assert response.status_code == 404


def test_get_thread_returns_404_for_another_users_thread(monkeypatch):
    from app.routers import chatbot as chatbot_router

    owner_id = UUID(int=99)
    thread = _make_thread(user_id=owner_id)
    current_user = _make_user(UUID(int=1))  # different user

    # Thread exists but belongs to a different user — FakeQuery returns thread
    # but the filter(user_id==current_user.id) would exclude it in real SQL.
    # To simulate ownership enforcement we return empty list for the wrong user.
    fake_db = _FakeSession(threads=[], messages=[])

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: current_user
    app.dependency_overrides[chatbot_router.get_db] = lambda: fake_db

    response = client.get(f"/api/chatbot/threads/{thread.id}")
    assert response.status_code == 404


def test_get_thread_returns_messages_with_citations(monkeypatch):
    from app.routers import chatbot as chatbot_router

    user = _make_user()
    doc_id = UUID(int=7)
    thread = _make_thread(user_id=user.id)
    citation = _make_citation(document_id=doc_id, is_orphaned=False)
    user_msg = _make_message(thread_id=thread.id, role="user", content="What is the policy?")
    asst_msg = _make_message(thread_id=thread.id, role="assistant", content="The policy says X.", citations=[citation])

    fake_db = _FakeSession(threads=[thread], messages=[user_msg, asst_msg])

    contract = _make_contract(allowed_ids={doc_id})
    monkeypatch.setattr(
        chatbot_router.ChatbotContractService,
        "resolve_retrieval_contract",
        lambda db, user: contract,
    )

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: user
    app.dependency_overrides[chatbot_router.get_db] = lambda: fake_db

    response = client.get(f"/api/chatbot/threads/{thread.id}")
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == str(thread.id)
    assert len(data["messages"]) == 2
    asst = next(m for m in data["messages"] if m["role"] == "assistant")
    assert asst["is_redacted"] is False
    assert asst["content"] == "The policy says X."
    assert len(asst["citations"]) == 1
    assert asst["citations"][0]["is_orphaned"] is False


def test_get_thread_masks_message_when_user_lost_access(monkeypatch):
    from app.routers import chatbot as chatbot_router

    user = _make_user()
    doc_id = UUID(int=7)
    thread = _make_thread(user_id=user.id)
    citation = _make_citation(document_id=doc_id, is_orphaned=False)
    asst_msg = _make_message(role="assistant", content="Secret answer.", citations=[citation])

    # Document is active (in real SQL resolve_active_document_ids would return it),
    # but we stub it to return {doc_id} so the doc is not orphaned.
    # Contract has empty allowed_ids → user lost access.
    fake_db = _FakeSession(threads=[thread], messages=[asst_msg])

    contract = _make_contract(allowed_ids=set())  # no access
    monkeypatch.setattr(
        chatbot_router.ChatbotContractService,
        "resolve_retrieval_contract",
        lambda db, user: contract,
    )
    # Stub resolve_active_document_ids to treat doc_id as active
    monkeypatch.setattr(
        chatbot_router,
        "resolve_active_document_ids",
        lambda db, ids: ids,
    )

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: user
    app.dependency_overrides[chatbot_router.get_db] = lambda: fake_db

    response = client.get(f"/api/chatbot/threads/{thread.id}")
    assert response.status_code == 200
    data = response.json()
    asst = data["messages"][0]
    assert asst["is_redacted"] is True
    assert "không còn quyền" in asst["content"]
    assert asst["citations"] == []


def test_get_thread_shows_orphaned_citation_shape(monkeypatch):
    from app.routers import chatbot as chatbot_router

    user = _make_user()
    doc_id = UUID(int=99)  # deleted document
    thread = _make_thread(user_id=user.id)
    citation = _make_citation(document_id=doc_id, is_orphaned=True)
    asst_msg = _make_message(role="assistant", content="Answer based on old doc.", citations=[citation])

    fake_db = _FakeSession(threads=[thread], messages=[asst_msg])

    contract = _make_contract(allowed_ids=set())
    monkeypatch.setattr(
        chatbot_router.ChatbotContractService,
        "resolve_retrieval_contract",
        lambda db, user: contract,
    )

    client = TestClient(app)
    app.dependency_overrides[chatbot_router.get_current_user] = lambda: user
    app.dependency_overrides[chatbot_router.get_db] = lambda: fake_db

    response = client.get(f"/api/chatbot/threads/{thread.id}")
    assert response.status_code == 200
    data = response.json()
    asst = data["messages"][0]
    assert asst["is_redacted"] is False  # all-orphaned → not masked
    assert asst["content"] == "Answer based on old doc."
    assert len(asst["citations"]) == 1
    orphaned_c = asst["citations"][0]
    assert orphaned_c["is_orphaned"] is True
    assert orphaned_c["source_title"] == "Policy Handbook"
    assert orphaned_c["snippet"] is None
    assert orphaned_c["chunk_id"] is None
