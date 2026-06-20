from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.model.document import Document
from app.model.message_citation import MessageCitation
from app.model.message import Message

_REDACTED_CONTENT = "[Nội dung không khả dụng — bạn không còn quyền xem tài liệu nguồn của câu trả lời này.]"


def resolve_active_document_ids(db: Session, document_ids: set[UUID]) -> set[UUID]:
    """Return the subset of document_ids that are currently active.

    A document is active when it exists AND ``deleted_at IS NULL`` AND
    ``status == 'ready'``. Anything missing, soft-deleted, or not-ready is
    treated as inactive (and therefore its citations are orphaned per §5.3).
    """
    if not document_ids:
        return set()
    stmt = select(Document.id).where(
        Document.id.in_(document_ids),
        Document.deleted_at.is_(None),
        Document.status == "ready",
    )
    return set(db.execute(stmt).scalars().all())


def is_citation_orphaned(citation: MessageCitation, active_document_ids: set[UUID]) -> bool:
    """§5.3 — a citation is orphaned when the cached flag is set OR the source
    document is no longer active. Current document state is the final source of
    truth, so a missed orphan-mark hook cannot leak a stale link on read.
    """
    if citation.is_orphaned:
        return True
    return citation.document_id not in active_document_ids


def redact_orphaned_citation(citation: MessageCitation) -> dict:
    """§5.4 — keep only classifying metadata for an orphaned citation; null out
    the verbatim/source-locating fields so a revoked document's content does not
    leak through the history channel.
    """
    return {
        "citation_no": citation.citation_no,
        "is_orphaned": True,
        "source_title": citation.source_title,
        "snippet": None,
        "page_number": None,
        "chunk_id": None,
        "document_version_id": None,
        "block_id": None,
    }


def citation_to_dict(citation: MessageCitation) -> dict:
    """Full (non-orphaned) citation snapshot for the thread-detail response."""
    return {
        "citation_no": citation.citation_no,
        "is_orphaned": False,
        "document_id": str(citation.document_id),
        "document_version_id": citation.document_version_id,
        "chunk_id": citation.chunk_id,
        "block_id": citation.block_id,
        "page_number": citation.page_number,
        "source_title": citation.source_title,
        "snippet": citation.snippet,
    }


def render_citation(citation: MessageCitation, active_document_ids: set[UUID]) -> dict:
    """Render a single persisted citation for API output, applying orphan
    redaction (§5.3/§5.4). Reused by the get-thread endpoint (§7).
    """
    if is_citation_orphaned(citation, active_document_ids):
        return redact_orphaned_citation(citation)
    return citation_to_dict(citation)


def should_mask_message(
    citations: list[MessageCitation],
    active_document_ids: set[UUID],
    allowed_document_ids: set[UUID],
) -> bool:
    """§6.3 — return True if the assistant message should be redacted.

    Masking fires when the user has lost access to ANY non-orphaned source
    document.  Citations whose document is already orphaned (deleted) are
    excluded from the access check — they are handled by orphan redaction
    (§5/§5.4) and do not trigger masking.

    An answer whose every citation is orphaned is NOT masked; the caller
    renders orphaned citations per §5.4 and keeps the answer text intact.
    """
    for citation in citations:
        # Skip citations where the document is gone/inactive — handled by §5.
        if is_citation_orphaned(citation, active_document_ids):
            continue
        # Non-orphaned citation: user must still have access.
        if citation.document_id not in allowed_document_ids:
            return True
    return False


def render_message(
    message: Message,
    active_document_ids: set[UUID],
    allowed_document_ids: set[UUID],
) -> dict:
    """Render one message for the thread-detail response, applying §6 masking
    and §5/§5.4 orphan redaction.

    - assistant messages: apply masking (§6.3) then citation rendering (§5.3/§5.4)
    - user messages: no masking, no citations
    """
    is_assistant = message.role == "assistant"
    citations_out: list[dict] = []
    is_redacted = False

    if is_assistant and message.citations:
        if should_mask_message(message.citations, active_document_ids, allowed_document_ids):
            is_redacted = True
        else:
            citations_out = [
                render_citation(c, active_document_ids) for c in message.citations
            ]

    return {
        "id": str(message.id),
        "role": message.role,
        "content": _REDACTED_CONTENT if is_redacted else message.content,
        "is_redacted": is_redacted,
        "citations": citations_out,
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }
