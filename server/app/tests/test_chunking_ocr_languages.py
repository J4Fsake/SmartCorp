"""OCR language config is passed through to unstructured partition_pdf."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.core.config import Settings
from app.services import chunking_service as chunking_module
from app.services.chunking_service import ChunkingService


def test_ingestion_ocr_languages_default_vie_eng():
    settings = Settings(INGESTION_OCR_LANGUAGES="vie,eng")
    assert settings.ingestion_ocr_languages == ["vie", "eng"]


def test_ingestion_ocr_languages_parses_csv_and_falls_back_on_empty():
    assert Settings(INGESTION_OCR_LANGUAGES=" eng , VIE ").ingestion_ocr_languages == [
        "eng",
        "vie",
    ]
    assert Settings(INGESTION_OCR_LANGUAGES="").ingestion_ocr_languages == ["vie", "eng"]
    assert Settings(INGESTION_OCR_LANGUAGES="   ").ingestion_ocr_languages == ["vie", "eng"]


def test_partition_pdf_receives_configured_ocr_languages(monkeypatch):
    fake_settings = SimpleNamespace(
        INGESTION_ENABLE_TABLE_EXTRACTION=False,
        INGESTION_ENABLE_OCR=True,
        INGESTION_SLOT_ACQUIRE_TIMEOUT_SECONDS=5,
        ingestion_ocr_languages=["vie", "eng"],
    )
    monkeypatch.setattr(chunking_module, "_SETTINGS", fake_settings)

    captured: dict = {}

    def _fake_partition_pdf(**kwargs):
        captured.update(kwargs)
        return []

    with patch.object(chunking_module, "partition_pdf", side_effect=_fake_partition_pdf):
        ChunkingService(verbose=False).partition_document(
            MagicMock(name="doc.pdf"),
            filename="doc.pdf",
        )

    assert captured.get("languages") == ["vie", "eng"]
