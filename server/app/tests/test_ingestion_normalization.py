from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from pypdf import PdfWriter

from app.helpers.text_normalize import normalize_for_dense, normalize_for_sparse
from app.schemas.qdrant_schema import Point
from app.services.ingestion_service import IngestionService


class TrackingEmbeddingService:
    def __init__(self):
        self.dense_inputs: list[str] = []
        self.sparse_inputs: list[str] = []

    def embed_dense(self, texts, batch_size=50):
        del batch_size
        self.dense_inputs.extend(texts)
        return [[0.1, 0.2, 0.3] for _ in texts]

    def embed_sparse(self, texts):
        self.sparse_inputs.extend(texts)
        return [SimpleNamespace(indices=[0, 1], values=[0.5, 0.3]) for _ in texts]


class DumpableRecord:
    def model_dump(self, mode="json"):
        del mode
        return {}


class CapturingQdrantService:
    def __init__(self):
        self.points: list[Point] = []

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
        point = Point.from_chunk(
            chunk=chunk,
            document_id=document_id,
            document_version_id=document_version_id,
            dense_vector=dense_vector,
            sparse_indices=sparse_indices,
            sparse_values=sparse_values,
            role_allowed=role_allowed,
            upload_date=upload_date,
            effective_date=effective_date,
        )
        self.points.append(point)
        return point

    def build_citation_from_chunk(self, chunk, document_id, document_version_id, upload_date=None, effective_date=None):
        del chunk, document_id, document_version_id, upload_date, effective_date
        return DumpableRecord()

    def build_evidence_from_chunk(self, chunk, document_id, document_version_id, upload_date=None, effective_date=None):
        del chunk, document_id, document_version_id, upload_date, effective_date
        return DumpableRecord()

    def upsert_points(self, points, batch_size=None):
        del batch_size
        return {"status": "ok", "count": len(points)}

    def replace_document_citations_and_evidence(self, document_id, document_version_id, citations, evidence):
        del document_id, document_version_id, citations, evidence
        return {"citations": 1, "evidence": 1}


class StubChunkingService:
    def __init__(self, split_chunks):
        self._split_chunks = split_chunks

    def offset_element_page_numbers(self, elements, offset: int) -> None:
        del elements, offset

    def partition_document(self, _file_path, filename=None, **_kwargs):
        del filename
        return {"elements": [SimpleNamespace(metadata=SimpleNamespace(page_number=1))]}

    def create_chunks_by_title(self, _elements):
        return ["dummy-chunk"]

    def summarise_chunks(self, _chunks, document_id=None):
        del document_id
        return [{"metadata": {"original_content": "{}"}, "page_content": "title"}]

    def split_chunks(self, _processed):
        return self._split_chunks


def _write_min_pdf(path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    with path.open("wb") as handle:
        writer.write(handle)


def test_ingestion_embed_path_uses_asymmetric_normalization_and_preserves_content(tmp_path):
    file_path = tmp_path / "ok.pdf"
    _write_min_pdf(file_path)

    original_text = "Chính sách nghỉ phép"
    original_hash = "hash-original-vi-chunk"
    split_chunks = [
        {
            "title": "Leave",
            "text": original_text,
            "type": "text",
            "page": 1,
            "file_url": "f.pdf",
            "parent_id": "p1",
            "order": 0,
            "chunk_id": "p1:0",
            "metadata": {
                "original_content": {
                    "page": 1,
                    "source_hash": original_hash,
                    "content_hash": original_hash,
                }
            },
        }
    ]

    tracking_embedding = TrackingEmbeddingService()
    capturing_qdrant = CapturingQdrantService()
    service = IngestionService(
        chunking_service=StubChunkingService(split_chunks),
        embedding_service=tracking_embedding,
        qdrant_service=capturing_qdrant,
        verbose=False,
    )

    out = service.ingest_pdf(str(file_path), document_id="doc-vi-1", role_allowed=["admin"])

    assert tracking_embedding.dense_inputs == [normalize_for_dense(original_text)]
    assert tracking_embedding.sparse_inputs == [normalize_for_sparse(original_text)]
    assert tracking_embedding.dense_inputs != tracking_embedding.sparse_inputs
    assert len(capturing_qdrant.points) == 1
    assert capturing_qdrant.points[0].payload.content == original_text
    assert out["chunks"][0]["metadata"]["content_hash"] == original_hash
    assert out["chunks"][0]["metadata"]["source_hash"] == original_hash
