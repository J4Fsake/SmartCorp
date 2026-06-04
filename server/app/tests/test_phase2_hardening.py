import pytest

from app.schemas.qdrant_schema import Point
from app.core.document_version_contract import build_version_ref, DocumentVersionContractError


def test_point_from_chunk_role_allowed_override_is_applied():
    chunk = {
        "text": "hello",
        "type": "text",
        "page": 1,
        "order": 0,
        "role_allowed": ["viewer"],
    }

    point = Point.from_chunk(
        chunk=chunk,
        document_id="doc-1",
        document_version_id="doc-1-v1",
        dense_vector=[0.1, 0.2],
        sparse_indices=[1],
        sparse_values=[0.5],
        role_allowed=["admin", "analyst"],
    )

    assert point.payload.role_allowed == ["admin", "analyst"]


def test_build_version_ref_requires_explicit_version_id():
    ref = build_version_ref(document_id="doc-123", document_version_id="doc-123-v5")
    assert ref.document_id == "doc-123"
    assert ref.document_version_id == "doc-123-v5"

    with pytest.raises(DocumentVersionContractError):
        build_version_ref(document_id="doc-123", document_version_id="")


def test_normalized_citation_evidence_include_document_version_id():
    chunk = {
        "text": "traceable text",
        "type": "text",
        "page": 2,
        "order": 1,
        "block_id": "b-1",
    }

    _, citation, evidence = Point._normalize_chunk_metadata(
        chunk=chunk,
        document_id="doc-v1",
        document_version_id="doc-v1-snapshot-7",
        upload_date=1,
        effective_date=1,
        role_allowed=["admin"],
    )

    assert citation.document_version_id == "doc-v1-snapshot-7"
    assert evidence.document_version_id == "doc-v1-snapshot-7"


def test_point_from_chunk_fails_when_document_version_id_missing():
    chunk = {"text": "hello", "type": "text", "page": 1, "order": 0}

    with pytest.raises((ValueError, DocumentVersionContractError)):
        Point.from_chunk(
            chunk=chunk,
            document_id="doc-1",
            document_version_id="",
            dense_vector=[0.1, 0.2],
            sparse_indices=[1],
            sparse_values=[0.5],
        )
