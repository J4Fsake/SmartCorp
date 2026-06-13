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


def test_version_resolver_keeps_latest_version_per_document_across_documents():
    docs = [
        # doc-1: old + new version — only the new version should survive
        {
            "document_id": "doc-1",
            "chunk_id": "d1-old",
            "content": "Doc1 v2020",
            "score": 0.40,
            "parent_id": "p1",
            "order": 1,
            "effective_date": "2020-01-01T00:00:00+00:00",
            "is_active": True,
        },
        {
            "document_id": "doc-1",
            "chunk_id": "d1-new",
            "content": "Doc1 v2025",
            "score": 0.55,
            "parent_id": "p2",
            "order": 1,
            "effective_date": "2025-01-01T00:00:00+00:00",
            "is_active": True,
        },
        # doc-2: single version, highest relevance — must not be dropped
        {
            "document_id": "doc-2",
            "chunk_id": "d2-only",
            "content": "Doc2 best match",
            "score": 0.95,
            "parent_id": "p3",
            "order": 1,
            "effective_date": "2021-01-01T00:00:00+00:00",
            "is_active": True,
        },
        # doc-3: single version, lowest relevance (but newest date)
        {
            "document_id": "doc-3",
            "chunk_id": "d3-only",
            "content": "Doc3 weak match",
            "score": 0.20,
            "parent_id": "p4",
            "order": 1,
            "effective_date": "2026-01-01T00:00:00+00:00",
            "is_active": True,
        },
    ]

    deduped = VersionResolver.deduplicate_documents(docs)
    result = VersionResolver.resolve_latest_documents(deduped)

    selected_ids = [c["document_id"] for c in result.selected_documents]
    selected_chunk_ids = [c["chunk_id"] for c in result.selected_documents]

    # All three logical documents represented; old doc-1 version dropped.
    assert set(selected_ids) == {"doc-1", "doc-2", "doc-3"}
    assert "d1-old" not in selected_chunk_ids
    assert "d1-new" in selected_chunk_ids
    # Ranked by relevance score, not effective date (doc-3 is newest but weakest).
    assert selected_chunk_ids[0] == "d2-only"
    assert selected_chunk_ids[-1] == "d3-only"
    assert result.resolution_reason == "latest_versions_across_documents"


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
