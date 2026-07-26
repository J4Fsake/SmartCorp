"""Integration-style tests for smart ingestion page routing."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import fitz
from app.services.ingestion_service import IngestionService
from app.tests.test_ingestion_pipeline import StubEmbeddingService, StubQdrantService


class RoutingCaptureChunkingService:
    def __init__(self):
        self.calls: list[dict] = []

    def offset_element_page_numbers(self, elements, offset: int) -> None:
        if offset <= 0:
            return
        for element in elements:
            metadata = getattr(element, "metadata", None)
            if metadata is not None and getattr(metadata, "page_number", None) is not None:
                metadata.page_number = int(metadata.page_number) + offset

    def partition_document(self, _file_stream, filename=None, **kwargs):
        match = re.search(r"#pages-(\d+)-(\d+)", str(filename or ""))
        assert match, f"expected page range in filename, got {filename!r}"
        start = int(match.group(1))
        end = int(match.group(2))
        self.calls.append({"filename": filename, **kwargs})
        elements = [
            SimpleNamespace(metadata=SimpleNamespace(page_number=page))
            for page in range(1, end - start + 2)
        ]
        return {"elements": elements, "table_count": 0, "image_count": 0, "ocr_count": 0}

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
        return [
            {
                "title": "t",
                "text": row["page_content"],
                "type": "text",
                "page": row["metadata"]["original_content"]["page"],
                "file_url": "f.pdf",
                "parent_id": "p1",
                "order": 0,
                "chunk_id": "p1:0",
                "metadata": {"original_content": {"page": row["metadata"]["original_content"]["page"]}},
            }
            for row in processed
        ]


def _write_text_pdf(path: Path, text: str, page_count: int = 1) -> None:
    doc = fitz.open()
    for _ in range(page_count):
        page = doc.new_page()
        page.insert_text((72, 72), text)
    doc.save(path)
    doc.close()


def _mk_service(chunking: RoutingCaptureChunkingService) -> IngestionService:
    return IngestionService(
        chunking_service=chunking,
        embedding_service=StubEmbeddingService(),
        qdrant_service=StubQdrantService(),
        verbose=False,
    )


def test_text_native_pdf_uses_fast_without_ocr(tmp_path, monkeypatch):
    file_path = tmp_path / "text-native.pdf"
    _write_text_pdf(
        file_path,
        "This is a text-native PDF page with enough characters to skip OCR during smart routing.",
        page_count=2,
    )
    chunking = RoutingCaptureChunkingService()
    svc = _mk_service(chunking)
    monkeypatch.setattr(
        svc.settings,
        "INGESTION_ENABLE_TABLE_EXTRACTION",
        False,
        raising=False,
    )

    out = svc.ingest_pdf(str(file_path), document_id="doc-text", role_allowed=["admin"])

    assert out["route_plan"]["route_counts"]["text_fast"] == 2
    assert all(call["strategy"] == "fast" for call in chunking.calls)
    assert all(call.get("enable_ocr") is False for call in chunking.calls)


def test_blank_pdf_uses_ocr_on_fast_strategy(tmp_path, monkeypatch):
    file_path = tmp_path / "scan.pdf"
    _write_text_pdf(file_path, "", page_count=1)
    chunking = RoutingCaptureChunkingService()
    svc = _mk_service(chunking)
    monkeypatch.setattr(svc.settings, "INGESTION_ENABLE_TABLE_EXTRACTION", False, raising=False)

    out = svc.ingest_pdf(str(file_path), document_id="doc-scan", role_allowed=["admin"])

    assert out["route_plan"]["route_counts"]["scan_ocr"] == 1
    assert chunking.calls[0]["strategy"] == "fast"
    assert chunking.calls[0]["enable_ocr"] is True


def test_legacy_ocr_kill_switch_forces_ocr_on_text_pages(tmp_path, monkeypatch):
    file_path = tmp_path / "legacy-ocr.pdf"
    _write_text_pdf(
        file_path,
        "Plenty of extractable text on this page so auto routing would skip OCR.",
    )
    chunking = RoutingCaptureChunkingService()
    svc = _mk_service(chunking)
    monkeypatch.setattr(svc.settings, "INGESTION_ENABLE_OCR_AUTO", False, raising=False)
    monkeypatch.setattr(svc.settings, "INGESTION_ENABLE_TABLE_EXTRACTION", False, raising=False)

    svc.ingest_pdf(str(file_path), document_id="doc-legacy-ocr", role_allowed=["admin"])

    assert chunking.calls[0]["enable_ocr"] is True


def test_gemini_embedding_retries_transient_429(monkeypatch):
    from app.services import gemini_client

    class FakeResponse:
        def __init__(self, status_code: int, body: str = "", headers: dict | None = None):
            self.status_code = status_code
            self.text = body
            self.headers = headers or {}

        def json(self):
            return {"embeddings": [{"values": [0.1, 0.2]}]}

    responses = [
        FakeResponse(429, body='{"error":"rate limit"}', headers={"Retry-After": "0"}),
        FakeResponse(200),
    ]

    def _fake_post(*_args, **_kwargs):
        return responses.pop(0)

    sleeps: list[float] = []
    monkeypatch.setattr(gemini_client.requests, "post", _fake_post)
    monkeypatch.setattr(gemini_client.time, "sleep", lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(
        gemini_client,
        "get_gemini_api_key",
        lambda: "test-key",
    )
    monkeypatch.setattr(
        gemini_client,
        "_embedding_settings",
        lambda: ("gemini-embedding-2", "models/gemini-embedding-2", 768),
    )

    vectors = gemini_client.gemini_batch_embed_texts(["hello"])
    assert vectors == [[0.1, 0.2]]
    assert sleeps == [0.0]
