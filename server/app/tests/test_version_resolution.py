from datetime import datetime, timezone

from app.core.version_resolution import VersionResolver


def test_version_resolver_selects_latest_effective_cluster_and_builds_clean_context():
    docs = [
        {
            "document_id": "doc-1",
            "chunk_id": "chunk-old-1",
            "content": "Policy 2020 part A",
            "page": 1,
            "score": 0.72,
            "parent_id": "p1",
            "order": 1,
            "effective_date": "2020-01-01T00:00:00+00:00",
            "is_active": True,
        },
        {
            "document_id": "doc-1",
            "chunk_id": "chunk-old-2",
            "content": "Policy 2020 part B",
            "page": 2,
            "score": 0.70,
            "parent_id": "p1",
            "order": 2,
            "effective_date": "2020-01-01T00:00:00+00:00",
            "is_active": True,
        },
        {
            "document_id": "doc-1",
            "chunk_id": "chunk-new-1",
            "content": "Policy 2025 part A",
            "page": 1,
            "score": 0.91,
            "parent_id": "p2",
            "order": 1,
            "effective_date": "2025-01-01T00:00:00+00:00",
            "is_active": True,
        },
        {
            "document_id": "doc-1",
            "chunk_id": "chunk-new-2",
            "content": "Policy 2025 part A",
            "page": 1,
            "score": 0.88,
            "parent_id": "p2",
            "order": 1,
            "effective_date": "2025-01-01T00:00:00+00:00",
            "is_active": True,
        },
    ]

    filtered = [doc for doc in docs if VersionResolver.is_temporally_valid(doc, datetime(2026, 1, 1, tzinfo=timezone.utc))]
    deduped = VersionResolver.deduplicate_documents(filtered)
    result = VersionResolver.resolve_latest_documents(deduped)

    assert result.selected_version_key == "doc-1:2025-01-01T00:00:00+00:00"
    assert len(result.selected_documents) == 1
    assert result.selected_documents[0]["chunk_id"] == "chunk-new-1"
    assert result.clean_context == "Policy 2025 part A"
    assert result.resolution_reason == "latest_effective_cluster_selected"
    assert result.cluster_summaries is not None
    assert len(result.cluster_summaries) == 2


def test_is_temporally_valid_rejects_future_effective_date():
    now = datetime(2024, 1, 1, tzinfo=timezone.utc)
    doc = {
        "document_id": "doc-2",
        "chunk_id": "chunk-future",
        "content": "Future policy",
        "effective_date": "2025-01-01T00:00:00+00:00",
        "is_active": True,
    }

    assert VersionResolver.is_temporally_valid(doc, now) is False
