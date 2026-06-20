"""
§8.5 — Transaction atomicity: assistant message + citations committed together.

Tests that _persist_message uses flush-only and that a crash between flush and
commit leaves no orphaned rows in the session.
"""
from __future__ import annotations

from uuid import UUID, uuid4
from types import SimpleNamespace

from app.model.message import Message
from app.model.message_citation import MessageCitation
from app.model.thread import Thread
from app.routers import chatbot as chatbot_router


# ---------------------------------------------------------------------------
# Fake session that tracks flush vs commit calls
# ---------------------------------------------------------------------------

class _TrackingSession:
    def __init__(self, existing_thread: object | None = None):
        self.added: list = []
        self.flush_calls = 0
        self.commit_calls = 0
        self.rollback_calls = 0
        self._thread = existing_thread

    def query(self, model):
        return _TrackingQuery(self, model)

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        self.flush_calls += 1

    def commit(self):
        self.commit_calls += 1

    def rollback(self):
        self.rollback_calls += 1


class _TrackingQuery:
    def __init__(self, session: _TrackingSession, model):
        self._session = session
        self._model = model

    def filter(self, *args, **kwargs):
        return self

    def one_or_none(self):
        if self._model is Thread:
            return self._session._thread
        return None

    def delete(self, synchronize_session=False):
        return 0


def _make_user(user_id: UUID | None = None) -> SimpleNamespace:
    uid = user_id or UUID(int=1)
    return SimpleNamespace(id=uid, role_id=None, role="admin")


# ---------------------------------------------------------------------------
# §8.5 — flush-only contract: _persist_message must NOT commit
# ---------------------------------------------------------------------------

def test_persist_message_uses_flush_not_commit():
    """_persist_message must call flush() and NOT commit() — the caller owns the transaction."""
    user = _make_user()
    thread_id = str(uuid4())
    db = _TrackingSession()

    result = chatbot_router._persist_message(
        db=db,
        current_user=user,
        thread_id=thread_id,
        role="assistant",
        content="Answer text.",
    )

    assert result is not None
    assert db.flush_calls >= 1, "flush() must be called at least once"
    assert db.commit_calls == 0, "_persist_message must NOT commit — caller owns the transaction"


def test_persist_message_returns_thread_and_message_ids():
    """_persist_message must return (thread_id, message_id) so citations can be linked."""
    user = _make_user()
    thread_id = str(uuid4())
    db = _TrackingSession()

    result = chatbot_router._persist_message(
        db=db,
        current_user=user,
        thread_id=thread_id,
        role="assistant",
        content="Answer text.",
    )

    assert result is not None
    assert len(result) == 2
    returned_thread_id, returned_message_id = result
    assert returned_thread_id == thread_id
    # message_id is a fresh UUID string
    UUID(returned_message_id)  # raises if not valid UUID


def test_citations_not_persisted_before_caller_commits():
    """Citations are inserted after flush but before commit — a rollback removes both."""
    user = _make_user()
    thread_id = str(uuid4())
    db = _TrackingSession()

    result = chatbot_router._persist_message(
        db=db,
        current_user=user,
        thread_id=thread_id,
        role="assistant",
        content="Answer text.",
    )
    assert result is not None
    _, message_id = result

    citation = {
        "citation_no": 1,
        "document_id": str(UUID(int=7)),
        "chunk_id": "chunk-1",
        "source_title": "Policy Handbook",
        "chunk_text": "Snippet text",
        "page_number": 1,
    }
    chatbot_router._persist_citations(db=db, message_id=message_id, citations=[citation])

    # Before commit: objects are in session.added but not yet committed
    message_rows = [o for o in db.added if isinstance(o, Message)]
    citation_rows = [o for o in db.added if isinstance(o, MessageCitation)]
    assert len(message_rows) == 1
    assert len(citation_rows) == 1
    # commit_calls is still 0 — caller has not committed yet
    assert db.commit_calls == 0


def test_rollback_after_flush_leaves_no_persisted_rows():
    """If the caller rolls back after flush, no rows are committed.
    This verifies the contract: flush ≠ commit, rollback removes both.
    """
    user = _make_user()
    thread_id = str(uuid4())
    db = _TrackingSession()

    result = chatbot_router._persist_message(
        db=db,
        current_user=user,
        thread_id=thread_id,
        role="assistant",
        content="Answer text.",
    )
    assert result is not None
    _, message_id = result

    chatbot_router._persist_citations(
        db=db,
        message_id=message_id,
        citations=[{"citation_no": 1, "document_id": str(UUID(int=7)), "chunk_id": "c1", "chunk_text": "t", "page_number": 1}],
    )

    # Simulate crash before commit → caller rolls back
    db.rollback()

    # Nothing was committed
    assert db.commit_calls == 0
    assert db.rollback_calls == 1
