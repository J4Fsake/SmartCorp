from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

from app.core.thread_view import (
    is_citation_orphaned,
    redact_orphaned_citation,
    render_citation,
)


def _citation(**overrides) -> SimpleNamespace:
    base = dict(
        citation_no=1,
        is_orphaned=False,
        document_id=UUID(int=7),
        document_version_id="v-2025",
        chunk_id="chunk-1",
        block_id="block-9",
        page_number=3,
        source_title="Policy Handbook",
        snippet="Verbatim snippet from the document",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


# --- §5.3 orphan detection (flag OR document state) ---

def test_orphaned_when_flag_set():
    c = _citation(is_orphaned=True)
    # Even though the document still appears active, the cached flag wins.
    assert is_citation_orphaned(c, active_document_ids={UUID(int=7)}) is True


def test_orphaned_when_document_inactive_despite_flag_false():
    # Missed-hook case: flag never got set, but the document is gone/not-ready.
    c = _citation(is_orphaned=False, document_id=UUID(int=99))
    assert is_citation_orphaned(c, active_document_ids={UUID(int=7)}) is True


def test_not_orphaned_when_active_and_flag_false():
    c = _citation(is_orphaned=False, document_id=UUID(int=7))
    assert is_citation_orphaned(c, active_document_ids={UUID(int=7)}) is False


# --- §5.4 redaction shape ---

def test_redact_orphaned_keeps_only_classifying_metadata():
    c = _citation(citation_no=2, source_title="Secret Doc")
    redacted = redact_orphaned_citation(c)
    assert redacted == {
        "citation_no": 2,
        "is_orphaned": True,
        "source_title": "Secret Doc",
        "snippet": None,
        "page_number": None,
        "chunk_id": None,
        "document_version_id": None,
        "block_id": None,
    }


def test_render_citation_redacts_orphaned_and_passes_through_active():
    orphaned = _citation(is_orphaned=True, snippet="leak me")
    rendered = render_citation(orphaned, active_document_ids=set())
    assert rendered["is_orphaned"] is True
    assert rendered["snippet"] is None
    assert "document_id" not in rendered  # redacted shape omits document_id

    active = _citation(is_orphaned=False, document_id=UUID(int=7))
    rendered_active = render_citation(active, active_document_ids={UUID(int=7)})
    assert rendered_active["is_orphaned"] is False
    assert rendered_active["snippet"] == "Verbatim snippet from the document"
    assert rendered_active["document_id"] == str(UUID(int=7))


# --- §5.1/§5.2 write-side hook: marks citations orphaned, never touches message text ---

class _FakeUpdateQuery:
    def __init__(self, recorder: dict):
        self._recorder = recorder

    def filter(self, *args, **kwargs):
        return self

    def update(self, values, synchronize_session=False):
        self._recorder["update_values"] = values
        self._recorder["update_calls"] += 1
        return 1


class _FakeSession:
    def __init__(self):
        self.recorder = {"update_calls": 0, "added": []}

    def add(self, obj):
        self.recorder["added"].append(obj)

    def query(self, model):
        from app.model.message_citation import MessageCitation

        assert model is MessageCitation
        return _FakeUpdateQuery(self.recorder)


def test_mark_document_deleted_orphans_citations_without_touching_text():
    from app.routers import items as items_router
    from app.model.message_citation import MessageCitation

    db = _FakeSession()
    document = SimpleNamespace(id=uuid4(), status="ready", deleted_at=None, error_message=None)

    items_router._mark_document_deleted(db, document, error_message="superseded_by_reupload")

    # Document soft-deleted
    assert document.status == "deleted"
    assert document.deleted_at is not None
    # Orphan UPDATE fired exactly once with is_orphaned=True
    assert db.recorder["update_calls"] == 1
    assert db.recorder["update_values"] == {MessageCitation.is_orphaned: True}
    # Only the document row was added — no Message object touched (§5.2 text immutable)
    assert db.recorder["added"] == [document]
