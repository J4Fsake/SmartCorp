from __future__ import annotations

from uuid import UUID, uuid4

from app.model.message_citation import MessageCitation
from app.routers import chatbot as chatbot_router


class FakeQuery:
    def __init__(self, session: "FakeSession"):
        self._session = session

    def filter(self, *args, **kwargs):
        return self

    def delete(self, synchronize_session=False):
        deleted = len(self._session.citations)
        self._session.citations.clear()
        self._session.delete_calls += 1
        return deleted


class FakeSession:
    """Minimal Session double capturing MessageCitation inserts and delete-then-insert."""

    def __init__(self):
        self.citations: list[MessageCitation] = []
        self.delete_calls = 0

    def query(self, model):
        assert model is MessageCitation
        return FakeQuery(self)

    def add(self, obj):
        if isinstance(obj, MessageCitation):
            self.citations.append(obj)

    def flush(self):
        pass

    def commit(self):
        pass


def _citation_dict(**overrides) -> dict:
    base = {
        "citation_no": 1,
        "document_id": str(UUID(int=7)),
        "document_version_id": "v-2025",
        "block_id": "block-9",
        "page_number": 3,
        "chunk_text": "Snapshot snippet text",
        "chunk_id": "chunk-1",
        "source_title": "Policy Handbook",
    }
    base.update(overrides)
    return base


def test_persist_citations_writes_snapshot_fields():
    db = FakeSession()
    message_id = str(uuid4())

    chatbot_router._persist_citations(
        db=db,
        message_id=message_id,
        citations=[_citation_dict(citation_no=1), _citation_dict(citation_no=2, chunk_id="chunk-2")],
    )

    assert len(db.citations) == 2
    first = db.citations[0]
    assert first.citation_no == 1
    assert first.message_id == UUID(message_id)
    assert first.document_id == UUID(int=7)
    assert first.document_version_id == "v-2025"
    assert first.block_id == "block-9"
    assert first.chunk_id == "chunk-1"
    assert first.page_number == 3
    assert first.source_title == "Policy Handbook"
    assert first.snippet == "Snapshot snippet text"
    assert [c.citation_no for c in db.citations] == [1, 2]


def test_persist_citations_is_idempotent_delete_then_insert():
    db = FakeSession()
    message_id = str(uuid4())

    chatbot_router._persist_citations(db=db, message_id=message_id, citations=[_citation_dict()])
    assert len(db.citations) == 1

    # Re-persist the same message replaces rather than duplicates (4.4)
    chatbot_router._persist_citations(db=db, message_id=message_id, citations=[_citation_dict()])
    assert db.delete_calls == 2
    assert len(db.citations) == 1


def test_persist_citations_nullable_version_and_block():
    db = FakeSession()
    chatbot_router._persist_citations(
        db=db,
        message_id=str(uuid4()),
        citations=[_citation_dict(document_version_id=None, block_id=None, page_number=None)],
    )

    assert len(db.citations) == 1
    only = db.citations[0]
    assert only.document_version_id is None
    assert only.block_id is None
    assert only.page_number is None


def test_persist_citations_skips_invalid_document_id():
    db = FakeSession()
    chatbot_router._persist_citations(
        db=db,
        message_id=str(uuid4()),
        citations=[_citation_dict(document_id=""), _citation_dict(document_id="not-a-uuid")],
    )
    assert db.citations == []
    # delete still runs once for idempotency even when nothing is inserted
    assert db.delete_calls == 1


def test_persist_citations_empty_list_clears_existing():
    db = FakeSession()
    message_id = str(uuid4())
    chatbot_router._persist_citations(db=db, message_id=message_id, citations=[_citation_dict()])
    assert len(db.citations) == 1

    # abstain/clarify path persists zero citations; a re-persist with [] clears
    chatbot_router._persist_citations(db=db, message_id=message_id, citations=[])
    assert db.citations == []
