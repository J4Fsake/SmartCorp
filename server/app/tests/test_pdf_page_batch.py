"""Unit tests for physical PDF page-batch helpers."""

from io import BytesIO

import pytest
from pypdf import PdfReader, PdfWriter

from app.services.pdf_page_batch import (
    extract_pdf_page_range,
    get_pdf_page_count,
    iter_pdf_page_batch_ranges,
)


def _build_pdf(page_count: int) -> bytes:
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=72, height=72)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_get_pdf_page_count():
    assert get_pdf_page_count(_build_pdf(3)) == 3
    assert get_pdf_page_count(b"") == 0


def test_iter_pdf_page_batch_ranges_twelve_pages_batch_five():
    assert list(iter_pdf_page_batch_ranges(12, 5)) == [(0, 5), (5, 10), (10, 12)]


def test_extract_pdf_page_range_produces_standalone_subset():
    source = _build_pdf(7)
    subset_bytes = extract_pdf_page_range(source, 2, 5).getvalue()
    assert get_pdf_page_count(subset_bytes) == 3
    reader = PdfReader(BytesIO(subset_bytes))
    assert len(reader.pages) == 3


def test_extract_pdf_page_range_rejects_invalid_start():
    source = _build_pdf(2)
    with pytest.raises(ValueError, match="pdf_batch_start_out_of_range"):
        extract_pdf_page_range(source, 2, 3)


def test_extract_pdf_page_range_rejects_empty_range():
    source = _build_pdf(2)
    with pytest.raises(ValueError, match="pdf_batch_range_empty"):
        extract_pdf_page_range(source, 1, 1)
