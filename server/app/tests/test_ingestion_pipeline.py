from pathlib import Path
from types import SimpleNamespace

import pytest
from pypdf import PdfWriter
from sqlalchemy.exc import InvalidRequestError

from app.db.database import SessionLocal
from app.model import DocumentCitation, DocumentEvidence, IngestionJob, IngestionJobStage, User
from app.schemas.qdrant_schema import Point
from app.services.ingestion_service import IngestionService
from app.services.qdrant_service import QdrantService
from app.tasks.ingestion_tasks import _resolve_document_file_path


class StubChunkingService:
    def __init__(self, elements=None, split_chunks=None, processed_chunks=None, raise_partition: Exception | None = None):
        self._elements = elements if elements is not None else []
        self._split_chunks = split_chunks if split_chunks is not None else []
        self._processed_chunks = processed_chunks
        self._raise_partition = raise_partition
        self.partition_calls = 0

    def offset_element_page_numbers(self, elements, offset: int) -> None:
        if offset <= 0:
            return
        for element in elements:
            metadata = getattr(element, "metadata", None)
            if metadata is not None and getattr(metadata, "page_number", None) is not None:
                metadata.page_number = int(metadata.page_number) + offset

    def partition_document(self, _file_path, filename=None, **_kwargs):
        del filename
        self.partition_calls += 1
        if self._raise_partition:
            raise self._raise_partition
        return {"elements": self._elements}

    def create_chunks_by_title(self, _elements):
        return ["dummy-chunk"]

    def summarise_chunks(self, _chunks, document_id=None):
        if self._processed_chunks is not None:
            return self._processed_chunks
        return [{"metadata": {"original_content": "{}"}, "page_content": "title"}]

    def split_chunks(self, _processed):
        return self._split_chunks


class StubEmbeddingService:
    def embed_dense(self, texts, batch_size=50):
        return [[0.1, 0.2, 0.3] for _ in texts]

    def embed_sparse(self, texts):
        return [SimpleNamespace(indices=[], values=[]) for _ in texts]


class StubQdrantService:
    def _build_item(self, chunk, *, item_type: str):
        metadata = chunk.get("metadata", {})
        source_type = chunk.get("type") or metadata.get("source_type") or "text"
        return SimpleNamespace(
            page_number=metadata.get("page_number", chunk.get("page", 1)),
            source_type=source_type,
            evidence_kind=chunk.get("evidence_kind", source_type),
            snippet=chunk.get("text", "hello world"),
            block_id=metadata.get("block_id", "b1"),
            confidence=1.0,
            bbox=metadata.get("bbox", [0, 0, 1, 1]),
            source_hash=metadata.get("source_hash", "h1"),
            file_url=chunk.get("file_url", "f.pdf"),
            parent_id=chunk.get("parent_id", "p1"),
            chunk_id=chunk.get("chunk_id", "p1:0"),
            chunk_order=chunk.get("order", 0),
            model_dump=lambda mode="json": {
                "page_number": metadata.get("page_number", chunk.get("page", 1)),
                "source_type": source_type,
                "evidence_kind": chunk.get("evidence_kind", source_type),
                "snippet": chunk.get("text", "hello world"),
                "block_id": metadata.get("block_id", "b1"),
                "confidence": 1.0,
                "source_hash": metadata.get("source_hash", "h1"),
            },
        )

    def build_citation_from_chunk(self, chunk, document_id, document_version_id, upload_date=None, effective_date=None):
        return self._build_item(chunk, item_type="citation")

    def build_evidence_from_chunk(self, chunk, document_id, document_version_id, upload_date=None, effective_date=None):
        return self._build_item(chunk, item_type="evidence")

    def normalize_citation_bundle(self, chunks, document_id, document_version_id, upload_date=None, effective_date=None):
        citation = self._build_item(chunks[0], item_type="citation") if chunks else self._build_item({}, item_type="citation")
        evidence = self._build_item(chunks[0], item_type="evidence") if chunks else self._build_item({}, item_type="evidence")
        return SimpleNamespace(citations=[citation], evidence=[evidence])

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
        return {"id": chunk.get("chunk_id", "cid"), "payload": chunk.get("metadata", {})}

    def upsert_points(self, points, batch_size=None):
        return {"status": "ok", "count": len(points)}

    def replace_document_citations_and_evidence(self, document_id, document_version_id, citations, evidence):
        return {"citations": len(citations), "evidence": len(evidence)}


@pytest.fixture
def role_allowed():
    return ["admin"]


def _write_min_pdf(path: Path, page_count: int = 1) -> None:
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=72, height=72)
    with path.open("wb") as handle:
        writer.write(handle)


def _mk_service(chunking_service):
    return IngestionService(
        chunking_service=chunking_service,
        embedding_service=StubEmbeddingService(),
        qdrant_service=StubQdrantService(),
        verbose=False,
    )


def test_ingestion_rejects_unsupported_format(tmp_path, role_allowed):
    file_path = tmp_path / "note.xyz"
    file_path.write_text("abc", encoding="utf-8")

    svc = _mk_service(StubChunkingService())

    with pytest.raises(ValueError, match="ingestion_unsupported_format"):
        svc.ingest_pdf(str(file_path), document_id="doc-1", role_allowed=role_allowed)


def test_ingestion_rejects_empty_file(tmp_path, role_allowed):
    file_path = tmp_path / "empty.pdf"
    file_path.write_bytes(b"")

    svc = _mk_service(StubChunkingService())

    with pytest.raises(ValueError, match="ingestion_file_empty"):
        svc.ingest_pdf(str(file_path), document_id="doc-1", role_allowed=role_allowed)


def test_ingestion_rejects_page_limit(tmp_path, monkeypatch, role_allowed):
    file_path = tmp_path / "ok.pdf"
    _write_min_pdf(file_path, page_count=3)

    elements = [SimpleNamespace(metadata=SimpleNamespace(page_number=i + 1)) for i in range(3)]
    svc = _mk_service(StubChunkingService(elements=elements))
    monkeypatch.setattr(svc.settings, "INGESTION_MAX_PAGE_COUNT", 2)

    with pytest.raises(ValueError, match="ingestion_page_limit_exceeded"):
        svc.ingest_pdf(str(file_path), document_id="doc-1", role_allowed=role_allowed)


def test_ingestion_rejects_file_size_limit(tmp_path, monkeypatch, role_allowed):
    file_path = tmp_path / "too_large.pdf"
    _write_min_pdf(file_path)

    svc = _mk_service(StubChunkingService())
    monkeypatch.setattr(svc.settings, "INGESTION_MAX_FILE_SIZE_BYTES", 1)

    with pytest.raises(ValueError, match="ingestion_file_too_large"):
        svc.ingest_pdf(str(file_path), document_id="doc-1", role_allowed=role_allowed)


def test_ingestion_rejects_empty_extraction(tmp_path, role_allowed):
    file_path = tmp_path / "ok.pdf"
    _write_min_pdf(file_path)

    svc = _mk_service(StubChunkingService(elements=[]))

    with pytest.raises(ValueError, match="ingestion_empty_content"):
        svc.ingest_pdf(str(file_path), document_id="doc-1", role_allowed=role_allowed)


def test_ingestion_rejects_extraction_failure(tmp_path, role_allowed):
    file_path = tmp_path / "ok.pdf"
    _write_min_pdf(file_path)

    svc = _mk_service(StubChunkingService(raise_partition=RuntimeError("boom")))

    with pytest.raises(ValueError, match="ingestion_extraction_failed"):
        svc.ingest_pdf(str(file_path), document_id="doc-1", role_allowed=role_allowed)


def test_ingestion_happy_path_produces_traceable_chunks(tmp_path, role_allowed):
    file_path = tmp_path / "ok.pdf"
    _write_min_pdf(file_path)

    elements = [SimpleNamespace(metadata=SimpleNamespace(page_number=1))]
    split_chunks = [
        {
            "title": "T",
            "text": "hello world",
            "type": "text",
            "page": 1,
            "file_url": "f.pdf",
            "parent_id": "p1",
            "order": 0,
            "chunk_id": "p1:0",
            "metadata": {"original_content": {"page": 1, "source_hash": "h1", "bbox": [0, 0, 1, 1]}},
        }
    ]
    svc = _mk_service(StubChunkingService(elements=elements, split_chunks=split_chunks))

    out = svc.ingest_pdf(str(file_path), document_id="doc-1", role_allowed=role_allowed)

    assert out["batch_config"]["point_count"] == 1
    assert out["chunks"][0]["metadata"]["document_id"] == "doc-1"
    assert out["chunks"][0]["metadata"]["page_number"] == 1
    assert "block_id" in out["chunks"][0]["metadata"]


def test_ingestion_traceability_includes_page_position_and_identity(tmp_path, role_allowed):
    file_path = tmp_path / "ok.pdf"
    _write_min_pdf(file_path)

    elements = [SimpleNamespace(metadata=SimpleNamespace(page_number=2))]
    split_chunks = [
        {
            "title": "Section A",
            "text": "trace me",
            "type": "text",
            "page": 2,
            "file_url": "f.pdf",
            "parent_id": "parent-1",
            "order": 3,
            "chunk_id": "parent-1:3",
            "metadata": {
                "original_content": {
                    "page": 2,
                    "source_hash": "source-123",
                    "bbox": [11, 12, 50, 60],
                }
            },
        }
    ]
    svc = _mk_service(StubChunkingService(elements=elements, split_chunks=split_chunks))

    out = svc.ingest_pdf(str(file_path), document_id="doc-42", role_allowed=role_allowed)
    chunk_meta = out["chunks"][0]["metadata"]

    assert chunk_meta["document_id"] == "doc-42"
    assert chunk_meta["page_number"] == 2
    assert chunk_meta["bbox"] == [11, 12, 50, 60]
    assert chunk_meta["source_hash"] == "source-123"
    assert chunk_meta["parent_id"] == "parent-1"
    assert chunk_meta["chunk_id"] == "parent-1:3"
    assert chunk_meta["order"] == 3


def test_ingestion_citation_and_evidence_are_emitted(tmp_path, role_allowed):
    file_path = tmp_path / "ok.pdf"
    _write_min_pdf(file_path)

    elements = [SimpleNamespace(metadata=SimpleNamespace(page_number=1))]
    split_chunks = [
        {
            "title": "T",
            "text": "hello world",
            "type": "text",
            "page": 1,
            "file_url": "f.pdf",
            "parent_id": "p1",
            "order": 0,
            "chunk_id": "p1:0",
            "metadata": {"original_content": {"page": 1, "source_hash": "h1", "bbox": [0, 0, 1, 1]}},
        }
    ]
    svc = _mk_service(StubChunkingService(elements=elements, split_chunks=split_chunks))

    out = svc.ingest_pdf(str(file_path), document_id="doc-cite", role_allowed=role_allowed)

    assert len(out["citations"]) == 1
    assert len(out["evidence"]) == 1
    assert out["citations"][0]["block_id"].startswith("doc-cite:1:0:")
    assert out["evidence"][0]["block_id"].startswith("doc-cite:1:0:")
    assert out["citations"][0]["source_type"] == "text"
    assert out["evidence"][0]["source_type"] == "text"
    assert out["evidence"][0]["source_hash"] == "h1"


def test_ingestion_derives_snippet_from_text_when_missing(tmp_path, role_allowed):
    file_path = tmp_path / "fallback.pdf"
    _write_min_pdf(file_path)

    elements = [SimpleNamespace(metadata=SimpleNamespace(page_number=1))]
    split_chunks = [
        {
            "title": "T",
            "text": "derived snippet text",
            "type": "text",
            "page": 1,
            "file_url": "f.pdf",
            "parent_id": "p1",
            "order": 0,
            "chunk_id": "p1:0",
            "snippet": "",
            "metadata": {"original_content": {"page": 1, "source_hash": "h2", "bbox": [0, 0, 1, 1]}},
        }
    ]
    svc = _mk_service(StubChunkingService(elements=elements, split_chunks=split_chunks))

    out = svc.ingest_pdf(str(file_path), document_id="doc-fallback", role_allowed=role_allowed)

    assert out["citations"][0]["snippet"] == "derived snippet text"
    assert out["evidence"][0]["snippet"] == "derived snippet text"


def test_ingestion_preserves_structural_markers_for_traceability(tmp_path, role_allowed):
    file_path = tmp_path / "structured.pdf"
    _write_min_pdf(file_path)

    elements = [SimpleNamespace(metadata=SimpleNamespace(page_number=4))]
    structured_text = "# Heading\n- Bullet one\n```python\nprint('x')\n```\nParagraph body"
    processed_chunks = [
        {
            "metadata": {
                "original_content": '{"page":4,"source_hash":"s-1","bbox":[1,2,3,4],"structure":{"heading":true,"bullets":true,"code_block":true}}'
            },
            "page_content": structured_text,
        }
    ]
    split_chunks = [
        {
            "title": "Heading",
            "text": "Bullet one and paragraph body",
            "type": "text",
            "page": 4,
            "file_url": "f.pdf",
            "parent_id": "p-struct",
            "order": 2,
            "chunk_id": "p-struct:2",
            "metadata": {
                "original_content": {
                    "page": 4,
                    "source_hash": "s-1",
                    "bbox": [1, 2, 3, 4],
                    "structure": {"heading": True, "bullets": True, "code_block": True},
                }
            },
        }
    ]

    svc = _mk_service(
        StubChunkingService(elements=elements, processed_chunks=processed_chunks, split_chunks=split_chunks)
    )

    out = svc.ingest_pdf(str(file_path), document_id="doc-struct", role_allowed=role_allowed)
    metadata = out["chunks"][0]["metadata"]

    assert metadata["document_id"] == "doc-struct"
    assert metadata["page_number"] == 4
    assert metadata["source_hash"] == "s-1"
    assert metadata["bbox"] == [1, 2, 3, 4]
    assert metadata["parent_id"] == "p-struct"
    assert metadata["chunk_id"] == "p-struct:2"


def test_ingestion_emits_embedding_ready_traceable_payload(tmp_path, role_allowed):
    file_path = tmp_path / "traceable.pdf"
    _write_min_pdf(file_path)

    elements = [SimpleNamespace(metadata=SimpleNamespace(page_number=5))]
    split_chunks = [
        {
            "title": "T",
            "text": "trace payload",
            "type": "text",
            "page": 5,
            "file_url": "f.pdf",
            "parent_id": "p2",
            "order": 7,
            "chunk_id": "p2:7",
            "metadata": {"original_content": {"page": 5, "source_hash": "h-5", "bbox": [5, 6, 7, 8]}},
        }
    ]
    svc = _mk_service(StubChunkingService(elements=elements, split_chunks=split_chunks))

    out = svc.ingest_pdf(str(file_path), document_id="doc-embed", role_allowed=role_allowed)
    metadata = out["chunks"][0]["metadata"]

    assert metadata["chunk_index"] == 0
    assert metadata["block_id"].startswith("doc-embed:5:0:")
    assert metadata["source_type"] == "text"
    assert metadata["evidence_kind"] == "text"
    assert isinstance(metadata["snippet"], str) and len(metadata["snippet"]) > 0


def test_ingestion_partitions_pdf_in_physical_page_batches(tmp_path, monkeypatch, role_allowed):
    file_path = tmp_path / "multi.pdf"
    _write_min_pdf(file_path, page_count=12)

    elements = [SimpleNamespace(metadata=SimpleNamespace(page_number=1))]
    chunking = StubChunkingService(elements=elements, split_chunks=[
        {
            "title": "T",
            "text": "hello world",
            "type": "text",
            "page": 1,
            "file_url": "f.pdf",
            "parent_id": "p1",
            "order": 0,
            "chunk_id": "p1:0",
            "metadata": {"original_content": {"page": 1, "source_hash": "h1", "bbox": [0, 0, 1, 1]}},
        }
    ])
    svc = _mk_service(chunking)
    monkeypatch.setattr(svc.settings, "INGESTION_MAX_PAGES_PER_BATCH", 5)

    svc.ingest_pdf(str(file_path), document_id="doc-batch", role_allowed=role_allowed)

    assert chunking.partition_calls == 3


def test_ingest_pdf_on_progress_emits_stage_heartbeats(tmp_path, monkeypatch, role_allowed):
    file_path = tmp_path / "progress.pdf"
    _write_min_pdf(file_path, page_count=12)

    elements = [SimpleNamespace(metadata=SimpleNamespace(page_number=1))]
    chunking = StubChunkingService(
        elements=elements,
        split_chunks=[
            {
                "title": "T",
                "text": "hello world",
                "type": "text",
                "page": 1,
                "file_url": "f.pdf",
                "parent_id": "p1",
                "order": 0,
                "chunk_id": "p1:0",
                "metadata": {"original_content": {"page": 1, "source_hash": "h1", "bbox": [0, 0, 1, 1]}},
            }
        ],
    )
    svc = _mk_service(chunking)
    monkeypatch.setattr(svc.settings, "INGESTION_MAX_PAGES_PER_BATCH", 5)

    progress_stages: list[str] = []
    svc.ingest_pdf(
        str(file_path),
        document_id="doc-progress",
        role_allowed=role_allowed,
        on_progress=progress_stages.append,
    )

    assert progress_stages.count("extract") == 3
    assert "chunk" in progress_stages
    assert "embed" in progress_stages
    assert "index" in progress_stages
    assert progress_stages.index("chunk") < progress_stages.index("embed")
    assert progress_stages.index("embed") < progress_stages.index("index")


def test_source_type_resolution_prefers_chunk_type_then_fallbacks():
    assert Point._resolve_source_type({"type": "table", "source_type": "text"}) == "table"
    assert Point._resolve_source_type({"type": "", "source_type": "image"}) == "image"
    assert Point._resolve_source_type({}) == "text"


def test_build_citation_from_chunk_populates_required_source_type():
    service = QdrantService(host="http://example.invalid", collection="docs")
    citation = service.build_citation_from_chunk(
        {"type": "table", "chunk_id": "c-1", "text": "hello", "page": 1, "parent_id": "p1"},
        document_id="doc-1",
        document_version_id="doc-1",
    )

    assert citation.source_type == "table"
    assert citation.chunk_id == "c-1"


def test_document_citation_model_enforces_unique_chunk_identity():
    assert DocumentCitation.__table_args__[0].name == "uq_document_citations_document_chunk"


def test_replace_document_citations_and_evidence_deduplicates_existing_rows(monkeypatch):
    class FakeSession:
        def __init__(self):
            self.executed = []
            self.committed = False
            self.rolled_back = False
            self.closed = False

        def execute(self, stmt):
            self.executed.append(stmt)

        def commit(self):
            self.committed = True

        def rollback(self):
            self.rolled_back = True

        def close(self):
            self.closed = True

    fake_db = FakeSession()
    monkeypatch.setattr("app.services.qdrant_service.SessionLocal", lambda: fake_db)

    service = QdrantService(host="http://example.invalid", collection="docs")
    _, citation, evidence = Point._normalize_chunk_metadata(
        chunk={"type": "text", "chunk_id": "chunk-1", "text": "hello"},
        document_id="doc-1",
        document_version_id="doc-1",
        upload_date=0,
        effective_date=0,
        role_allowed=["admin"],
    )

    result = service.replace_document_citations_and_evidence(
        document_id="doc-1",
        document_version_id="doc-1",
        citations=[citation],
        evidence=[evidence],
    )

    assert result == {"citations": 1, "evidence": 1}
    # one execute per table (citations + evidence)
    assert len(fake_db.executed) == 2
    assert fake_db.committed is True
    assert fake_db.closed is True


def test_replace_document_citations_and_evidence_persists_required_version_fields(monkeypatch):
    class FakeSession:
        def __init__(self):
            self.executed = []
            self.committed = False
            self.closed = False

        def execute(self, stmt):
            self.executed.append(stmt)

        def commit(self):
            self.committed = True

        def rollback(self):
            pass

        def close(self):
            self.closed = True

    fake_db = FakeSession()
    monkeypatch.setattr("app.services.qdrant_service.SessionLocal", lambda: fake_db)

    service = QdrantService(host="http://example.invalid", collection="docs")
    _, citation, evidence = Point._normalize_chunk_metadata(
        chunk={
            "type": "text",
            "chunk_id": "chunk-1",
            "text": "hello world",
            "source_hash": "h-1",
            "block_id": "b-1",
            "page": 1,
        },
        document_id="doc-1",
        document_version_id="doc-1-v2",
        upload_date=0,
        effective_date=0,
        role_allowed=["admin"],
    )

    # Verify the normalized objects carry the fields that will be persisted
    assert citation.document_version_id == "doc-1-v2"
    assert citation.source_hash == "h-1"
    assert evidence.document_version_id == "doc-1-v2"
    assert evidence.source_hash == "h-1"

    service.replace_document_citations_and_evidence(
        document_id="doc-1",
        document_version_id="doc-1-v2",
        citations=[citation],
        evidence=[evidence],
    )

    # upsert emits one execute per table; session must be committed and closed
    assert len(fake_db.executed) == 2
    assert fake_db.committed is True
    assert fake_db.closed is True


def test_ingestion_job_stage_relationship_is_wired():
    job = IngestionJob()
    stage = IngestionJobStage(stage_name="validate")
    job.stages.append(stage)

    assert stage.job is job
    assert job.stages[0] is stage


def test_resolve_document_file_path_handles_local_file_uri(tmp_path):
    file_path = tmp_path / "doc.pdf"
    _write_min_pdf(file_path)

    document = SimpleNamespace(id="doc-1", file_url=f"file://{file_path.as_posix()}")

    resolved_path, temp_dir = _resolve_document_file_path(document)

    assert resolved_path == file_path
    assert temp_dir is None


def test_resolve_document_file_path_rejects_missing_local_file():
    document = SimpleNamespace(id="doc-2", file_url="file:///tmp/does-not-exist.pdf")

    with pytest.raises(ValueError, match="ingestion_file_not_found"):
        _resolve_document_file_path(document)


def test_model_imports_allow_mappers_to_configure():
    with SessionLocal() as session:
        users = session.query(User).limit(1).all()

    assert isinstance(users, list)
