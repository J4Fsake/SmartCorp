"""Measurable AC tests for ingestion resilience (tasks.md §6.2, §6.3, §6.3b, §6.9)."""

from __future__ import annotations

import re
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services.ingestion_service import IngestionService
from app.services.qdrant_service import (
    delete_document_qdrant_payload,
    extract_point_ids_from_scroll_result,
)
from app.tests.test_ingestion_pipeline import (
    StubEmbeddingService,
    _mk_service,
    _write_min_pdf,
)


class BatchAwareStubChunkingService:
    """Returns one element per page in each physical batch; filename carries page range."""

    def __init__(self, *, fail_on_partition_call: int | None = None):
        self.partition_calls = 0
        self._fail_on_partition_call = fail_on_partition_call
        self._correlation_id = "corr-test01"

    def offset_element_page_numbers(self, elements, offset: int) -> None:
        if offset <= 0:
            return
        for element in elements:
            metadata = getattr(element, "metadata", None)
            if metadata is not None and getattr(metadata, "page_number", None) is not None:
                metadata.page_number = int(metadata.page_number) + offset

    def partition_document(self, _file_stream, filename=None, **_kwargs):
        self.partition_calls += 1
        if self._fail_on_partition_call is not None and self.partition_calls == self._fail_on_partition_call:
            raise RuntimeError(f"parse batch {self.partition_calls} failed")

        match = re.search(r"#pages-(\d+)-(\d+)", str(filename or ""))
        if not match:
            raise AssertionError(f"expected batch label in filename, got {filename!r}")
        abs_start = int(match.group(1))
        abs_end = int(match.group(2))
        batch_page_count = abs_end - abs_start + 1
        # partition_pdf returns page numbers relative to the subset; ingest_pdf applies offset.
        elements = [
            SimpleNamespace(metadata=SimpleNamespace(page_number=page))
            for page in range(1, batch_page_count + 1)
        ]
        return {"elements": elements}

    def create_chunks_by_title(self, elements):
        return list(elements)

    def summarise_chunks(self, chunks, document_id=None):
        del document_id
        return [
            {
                "metadata": {"original_content": {"page": el.metadata.page_number}},
                "page_content": f"page {el.metadata.page_number}",
            }
            for el in chunks
        ]

    def split_chunks(self, processed):
        split_chunks = []
        for idx, chunk in enumerate(processed):
            page = chunk["metadata"]["original_content"]["page"]
            split_chunks.append(
                {
                    "title": f"Page {page}",
                    "text": chunk["page_content"],
                    "type": "text",
                    "page": page,
                    "file_url": "multi.pdf",
                    "parent_id": f"p-{page}",
                    "order": 0,
                    "chunk_id": f"p-{page}:0",
                    "metadata": {
                        "original_content": {
                            "page": page,
                            "source_hash": f"h-{page}",
                            "bbox": [0, 0, 1, 1],
                        }
                    },
                }
            )
        return split_chunks


class TrackingStubQdrantService:
    def __init__(self):
        self.upsert_calls: list[int] = []
        self.replace_calls: list[int] = []

    def build_citation_from_chunk(self, chunk, document_id, document_version_id, upload_date=None, effective_date=None):
        del upload_date, effective_date
        page = chunk.get("page", 1)
        return SimpleNamespace(
            block_id=f"{document_id}:{page}:0:corr",
            source_type="text",
            chunk_id=chunk.get("chunk_id", "c1"),
            model_dump=lambda mode="json": {"block_id": f"{document_id}:{page}:0:corr"},
        )

    def build_evidence_from_chunk(self, chunk, document_id, document_version_id, upload_date=None, effective_date=None):
        return self.build_citation_from_chunk(chunk, document_id, document_version_id)

    def build_point_from_chunk(
        self,
        chunk,
        document_id,
        document_version_id,
        dense_vector,
        sparse_indices,
        sparse_values,
        role_allowed,
        upload_date=None,
        effective_date=None,
    ):
        del dense_vector, sparse_indices, sparse_values, role_allowed, upload_date, effective_date
        return {"id": chunk.get("chunk_id"), "payload": chunk.get("metadata", {})}

    def upsert_points(self, points, batch_size=None):
        del batch_size
        self.upsert_calls.append(len(points))
        return {"status": "ok", "count": len(points)}

    def replace_document_citations_and_evidence(self, document_id, document_version_id, citations, evidence):
        del document_id, document_version_id
        self.replace_calls.append(len(citations))
        return {"citations": len(citations), "evidence": len(evidence)}


@pytest.fixture
def role_allowed():
    return ["admin"]


def test_page_batch_merge_covers_pages_one_through_twelve(tmp_path, monkeypatch, role_allowed):
    """§6.2 — 12-page PDF, batch size 5 → 3 parses, page_number 1–12, valid block_id."""
    file_path = tmp_path / "multi.pdf"
    _write_min_pdf(file_path, page_count=12)

    chunking = BatchAwareStubChunkingService()
    svc = IngestionService(
        chunking_service=chunking,
        embedding_service=StubEmbeddingService(),
        qdrant_service=TrackingStubQdrantService(),
        verbose=False,
    )
    monkeypatch.setattr(svc.settings, "INGESTION_MAX_PAGES_PER_BATCH", 5)
    monkeypatch.setattr(svc.settings, "INGESTION_HEAVY_MAX_PAGES_PER_BATCH", 5)

    out = svc.ingest_pdf(str(file_path), document_id="doc-batch", role_allowed=role_allowed)

    assert chunking.partition_calls == 3
    page_numbers = sorted(chunk["metadata"]["page_number"] for chunk in out["chunks"])
    assert page_numbers == list(range(1, 13))
    for chunk in out["chunks"]:
        block_id = chunk["metadata"]["block_id"]
        assert block_id.startswith("doc-batch:")
        parts = block_id.split(":")
        assert len(parts) == 4
        assert parts[1] == str(chunk["metadata"]["page_number"])


def test_all_or_nothing_failure_at_parse_batch_two_leaves_no_persistence(tmp_path, monkeypatch, role_allowed):
    """§6.3 — failure at parse batch 2 → no Qdrant upsert, no PG citations."""
    file_path = tmp_path / "fail-batch-2.pdf"
    _write_min_pdf(file_path, page_count=12)

    chunking = BatchAwareStubChunkingService(fail_on_partition_call=2)
    qdrant = TrackingStubQdrantService()
    svc = IngestionService(
        chunking_service=chunking,
        embedding_service=StubEmbeddingService(),
        qdrant_service=qdrant,
        verbose=False,
    )
    monkeypatch.setattr(svc.settings, "INGESTION_MAX_PAGES_PER_BATCH", 5)
    monkeypatch.setattr(svc.settings, "INGESTION_HEAVY_MAX_PAGES_PER_BATCH", 5)

    with pytest.raises(ValueError, match="ingestion_extraction_failed"):
        svc.ingest_pdf(str(file_path), document_id="doc-aon", role_allowed=role_allowed)

    assert chunking.partition_calls == 2
    assert qdrant.upsert_calls == []
    assert qdrant.replace_calls == []


def test_paginated_delete_removes_more_than_one_scroll_batch():
    """§6.3b — mock >1000 Qdrant points → cleanup removes all via paginated scroll/delete."""
    mock_qdrant = MagicMock()
    first_batch = [{"id": f"pt-{i}"} for i in range(1000)]
    second_batch = [{"id": f"pt-{i}"} for i in range(1000, 1500)]
    mock_qdrant.scroll.side_effect = [
        {"result": {"points": first_batch}},
        {"result": {"points": second_batch}},
        {"result": {"points": []}},
    ]

    deleted = delete_document_qdrant_payload("doc-big", qdrant_service=mock_qdrant, scroll_limit=1000)

    assert deleted == 1500
    assert mock_qdrant.scroll.call_count == 3
    assert mock_qdrant.delete_points.call_count == 2
    mock_qdrant.delete_points.assert_any_call([f"pt-{i}" for i in range(1000)])
    mock_qdrant.delete_points.assert_any_call([f"pt-{i}" for i in range(1000, 1500)])


def test_extract_point_ids_supports_nested_and_flat_scroll_shapes():
    nested = {"result": {"points": [{"id": "a"}, {"id": "b"}]}}
    flat = {"points": [{"id": "c"}]}
    assert extract_point_ids_from_scroll_result(nested) == ["a", "b"]
    assert extract_point_ids_from_scroll_result(flat) == ["c"]
    assert extract_point_ids_from_scroll_result({}) == []


def test_batch_boundary_heading_spanning_pages_five_and_six_produces_separate_chunks(
    tmp_path, monkeypatch, role_allowed
):
    """§6.9 — document v1 baseline: heading spanning pages 5–6 yields separate per-page chunks."""
    file_path = tmp_path / "boundary.pdf"
    _write_min_pdf(file_path, page_count=12)

    chunking = BatchAwareStubChunkingService()
    svc = IngestionService(
        chunking_service=chunking,
        embedding_service=StubEmbeddingService(),
        qdrant_service=TrackingStubQdrantService(),
        verbose=False,
    )
    monkeypatch.setattr(svc.settings, "INGESTION_MAX_PAGES_PER_BATCH", 5)
    monkeypatch.setattr(svc.settings, "INGESTION_HEAVY_MAX_PAGES_PER_BATCH", 5)

    out = svc.ingest_pdf(str(file_path), document_id="doc-boundary", role_allowed=role_allowed)
    pages_five_and_six = [
        chunk for chunk in out["chunks"] if chunk["metadata"]["page_number"] in {5, 6}
    ]

    assert len(pages_five_and_six) == 2
    assert {chunk["metadata"]["page_number"] for chunk in pages_five_and_six} == {5, 6}
    assert pages_five_and_six[0]["metadata"]["chunk_id"] != pages_five_and_six[1]["metadata"]["chunk_id"]
