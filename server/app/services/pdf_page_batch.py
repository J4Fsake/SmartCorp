"""Physical PDF page-batch helpers for ingestion parse-stage RAM bounding.

v1 known gaps (ADR-0009 / tasks.md §2.6):
- Callers may still load the full PDF into memory once via ``read()`` for slicing.
- Embed-stage OOM and deferred-upsert RAM spikes are out of parse-batching scope.
"""

from __future__ import annotations

from collections.abc import Iterator
from io import BytesIO

from pypdf import PdfReader, PdfWriter


def get_pdf_page_count(pdf_bytes: bytes) -> int:
    """Return total page count for a PDF byte buffer."""
    if not pdf_bytes:
        return 0
    reader = PdfReader(BytesIO(pdf_bytes))
    return len(reader.pages)


def extract_pdf_page_range(pdf_bytes: bytes, start: int, end: int) -> BytesIO:
    """Extract pages ``[start, end)`` (0-indexed) into a standalone in-memory PDF."""
    reader = PdfReader(BytesIO(pdf_bytes))
    page_count = len(reader.pages)
    if start < 0 or start >= page_count:
        raise ValueError("pdf_batch_start_out_of_range")
    bounded_end = min(end, page_count)
    if bounded_end <= start:
        raise ValueError("pdf_batch_range_empty")

    writer = PdfWriter()
    for page_index in range(start, bounded_end):
        writer.add_page(reader.pages[page_index])

    out = BytesIO()
    writer.write(out)
    out.seek(0)
    return out


def iter_pdf_page_batch_ranges(page_count: int, batch_size: int) -> Iterator[tuple[int, int]]:
    """Yield ``(start, end)`` page index pairs for sequential physical batches."""
    if page_count <= 0:
        return
    size = max(1, int(batch_size))
    start = 0
    while start < page_count:
        yield start, min(start + size, page_count)
        start += size
