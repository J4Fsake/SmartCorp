from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

from app.core.thread_view import (
    _REDACTED_CONTENT,
    render_message,
    should_mask_message,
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


def _message(role: str = "assistant", citations: list | None = None, **overrides) -> SimpleNamespace:
    base = dict(
        id=uuid4(),
        role=role,
        content="This is the answer.",
        created_at=datetime(2026, 6, 20, 12, 0, tzinfo=timezone.utc),
        citations=citations or [],
    )
    base.update(overrides)
    return SimpleNamespace(**base)


# --- §6.3 should_mask_message ---

def test_mask_when_user_lost_access_to_non_orphaned_doc():
    doc_id = UUID(int=7)
    c = _citation(document_id=doc_id, is_orphaned=False)
    # document is active but user no longer has access
    assert should_mask_message([c], active_document_ids={doc_id}, allowed_document_ids=set()) is True


def test_no_mask_when_user_retains_access():
    doc_id = UUID(int=7)
    c = _citation(document_id=doc_id, is_orphaned=False)
    assert should_mask_message([c], active_document_ids={doc_id}, allowed_document_ids={doc_id}) is False


def test_no_mask_when_all_citations_orphaned():
    # D4 rule: answer grounded only on orphaned docs is NOT masked — handled by §5
    doc_id = UUID(int=7)
    c = _citation(document_id=doc_id, is_orphaned=True)
    # Even if user has no access, orphaned citations are excluded from masking check
    assert should_mask_message([c], active_document_ids=set(), allowed_document_ids=set()) is False


def test_mask_when_any_non_orphaned_doc_inaccessible():
    doc_accessible = UUID(int=1)
    doc_forbidden = UUID(int=2)
    citations = [
        _citation(document_id=doc_accessible, is_orphaned=False),
        _citation(document_id=doc_forbidden, is_orphaned=False),
    ]
    active = {doc_accessible, doc_forbidden}
    allowed = {doc_accessible}  # user lost access to doc_forbidden
    assert should_mask_message(citations, active_document_ids=active, allowed_document_ids=allowed) is True


def test_no_mask_empty_citations():
    assert should_mask_message([], active_document_ids=set(), allowed_document_ids=set()) is False


# --- §6.4 access via membership (not role) must NOT be masked ---

def test_no_mask_when_access_retained_via_membership():
    # membership-granted doc_id present in allowed_document_ids — must not mask
    doc_id = UUID(int=42)
    c = _citation(document_id=doc_id, is_orphaned=False)
    assert should_mask_message([c], active_document_ids={doc_id}, allowed_document_ids={doc_id}) is False


# --- render_message integration ---

def test_render_message_masks_content_and_clears_citations():
    doc_id = UUID(int=7)
    msg = _message(
        role="assistant",
        content="Secret answer about the policy.",
        citations=[_citation(document_id=doc_id, is_orphaned=False)],
    )
    rendered = render_message(msg, active_document_ids={doc_id}, allowed_document_ids=set())

    assert rendered["is_redacted"] is True
    assert rendered["content"] == _REDACTED_CONTENT
    assert rendered["citations"] == []


def test_render_message_passes_through_when_access_retained():
    doc_id = UUID(int=7)
    msg = _message(
        role="assistant",
        content="Normal answer.",
        citations=[_citation(document_id=doc_id, is_orphaned=False)],
    )
    rendered = render_message(msg, active_document_ids={doc_id}, allowed_document_ids={doc_id})

    assert rendered["is_redacted"] is False
    assert rendered["content"] == "Normal answer."
    assert len(rendered["citations"]) == 1
    assert rendered["citations"][0]["is_orphaned"] is False


def test_render_message_user_message_never_masked():
    doc_id = UUID(int=7)
    msg = _message(role="user", content="What is the policy?", citations=[])
    rendered = render_message(msg, active_document_ids=set(), allowed_document_ids=set())

    assert rendered["is_redacted"] is False
    assert rendered["content"] == "What is the policy?"
    assert rendered["citations"] == []


def test_render_message_all_orphaned_not_masked_text_intact():
    # Answer grounded only on deleted doc — text kept, orphaned citations redacted
    doc_id = UUID(int=99)
    msg = _message(
        role="assistant",
        content="Answer based on deleted doc.",
        citations=[_citation(document_id=doc_id, is_orphaned=True)],
    )
    rendered = render_message(msg, active_document_ids=set(), allowed_document_ids=set())

    assert rendered["is_redacted"] is False
    assert rendered["content"] == "Answer based on deleted doc."
    assert len(rendered["citations"]) == 1
    assert rendered["citations"][0]["is_orphaned"] is True
    assert rendered["citations"][0]["snippet"] is None


def test_render_message_mixed_orphaned_and_forbidden_masks():
    # One citation orphaned (ignored), one non-orphaned but forbidden → mask
    doc_orphaned = UUID(int=1)
    doc_forbidden = UUID(int=2)
    msg = _message(
        role="assistant",
        citations=[
            _citation(document_id=doc_orphaned, is_orphaned=True),
            _citation(document_id=doc_forbidden, is_orphaned=False),
        ],
    )
    # doc_forbidden is active but user has no access
    rendered = render_message(
        msg,
        active_document_ids={doc_forbidden},
        allowed_document_ids=set(),
    )
    assert rendered["is_redacted"] is True
    assert rendered["citations"] == []
