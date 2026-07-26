"""Unit tests for PyMuPDF page probe and route grouping."""

from __future__ import annotations

import fitz

from app.core.config import Settings
from app.services.pdf_page_probe import (
    PageRoute,
    build_route_plan,
    group_parse_batches,
    probe_pages,
    resolve_parse_batch_size,
    route_counts,
)


def _pdf_with_text_pages(texts: list[str]) -> bytes:
    doc = fitz.open()
    for text in texts:
        page = doc.new_page()
        page.insert_text((72, 72), text)
    payload = doc.tobytes()
    doc.close()
    return payload


def _blank_pdf(page_count: int = 1) -> bytes:
    doc = fitz.open()
    for _ in range(page_count):
        doc.new_page()
    payload = doc.tobytes()
    doc.close()
    return payload


def test_probe_marks_text_native_page_as_not_needing_ocr():
    pdf_bytes = _pdf_with_text_pages(
        ["This page has enough extractable text to skip OCR during ingestion routing."]
    )
    probes = probe_pages(pdf_bytes, ocr_text_char_threshold=60)
    assert len(probes) == 1
    assert probes[0].needs_ocr is False


def test_probe_marks_blank_page_as_needing_ocr():
    pdf_bytes = _blank_pdf()
    probes = probe_pages(pdf_bytes, ocr_text_char_threshold=60)
    assert len(probes) == 1
    assert probes[0].needs_ocr is True


def test_group_parse_batches_groups_consecutive_same_route_and_caps_size():
    settings = Settings(
        INGESTION_ENABLE_TABLE_EXTRACTION=False,
        INGESTION_ENABLE_OCR=True,
        INGESTION_ENABLE_OCR_AUTO=True,
    )
    pdf_bytes = _blank_pdf(page_count=6)
    routed = build_route_plan(probe_pages(pdf_bytes, ocr_text_char_threshold=60), settings)
    batches = group_parse_batches(routed, batch_size=5)
    assert len(batches) == 2
    assert batches[0].start == 0 and batches[0].end == 5
    assert batches[1].start == 5 and batches[1].end == 6
    assert all(batch.route == PageRoute.SCAN_OCR for batch in batches)


def test_resolve_parse_batch_size_uses_heavy_cap_for_scan_majority():
    settings = Settings(
        INGESTION_MAX_PAGES_PER_BATCH=5,
        INGESTION_HEAVY_MAX_PAGES_PER_BATCH=2,
        INGESTION_HEAVY_PAGE_COUNT_THRESHOLD=100,
        INGESTION_HEAVY_FILE_SIZE_BYTES_THRESHOLD=10_000_000,
    )
    pdf_bytes = _blank_pdf(page_count=4)
    routed = build_route_plan(probe_pages(pdf_bytes, ocr_text_char_threshold=60), settings)
    assert resolve_parse_batch_size(
        settings=settings,
        page_count=4,
        file_size_bytes=1000,
        routed_pages=routed,
    ) == 2


def test_legacy_table_mode_forces_hi_res_on_text_pages():
    settings = Settings(
        INGESTION_ENABLE_TABLE_EXTRACTION=True,
        INGESTION_ENABLE_TABLE_EXTRACTION_AUTO=False,
        INGESTION_ENABLE_OCR=False,
    )
    pdf_bytes = _pdf_with_text_pages(["Native text page with plenty of characters for routing."])
    routed = build_route_plan(probe_pages(pdf_bytes, ocr_text_char_threshold=60), settings)
    assert route_counts(routed) == {
        "text_fast": 0,
        "scan_ocr": 0,
        "table_hi_res": 1,
    }
    assert routed[0].strategy == "hi_res"
    assert routed[0].infer_tables is True


def test_global_ocr_disabled_never_assigns_scan_route():
    settings = Settings(
        INGESTION_ENABLE_TABLE_EXTRACTION=False,
        INGESTION_ENABLE_OCR=False,
        INGESTION_ENABLE_OCR_AUTO=True,
    )
    pdf_bytes = _blank_pdf()
    routed = build_route_plan(probe_pages(pdf_bytes, ocr_text_char_threshold=60), settings)
    assert routed[0].route == PageRoute.TEXT_FAST
    assert routed[0].enable_ocr is False
