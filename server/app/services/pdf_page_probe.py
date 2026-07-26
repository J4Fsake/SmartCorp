"""Cheap per-page PDF classification via PyMuPDF for ingestion route planning."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import fitz

from app.core.config import Settings, get_settings


class PageRoute(str, Enum):
    TEXT_FAST = "text_fast"
    SCAN_OCR = "scan_ocr"
    TABLE_HI_RES = "table_hi_res"


@dataclass(frozen=True)
class PageProbe:
    page_index: int
    text_char_count: int
    table_line_count: int
    needs_ocr: bool
    needs_hi_res: bool


@dataclass(frozen=True)
class RoutedPage:
    page_index: int
    route: PageRoute
    enable_ocr: bool
    infer_tables: bool
    strategy: str


@dataclass(frozen=True)
class ParseBatch:
    start: int
    end: int
    route: PageRoute
    strategy: str
    enable_ocr: bool
    infer_tables: bool


def _count_table_like_lines(page: fitz.Page) -> int:
    line_count = 0
    try:
        drawings = page.get_drawings()
    except Exception:
        return 0
    for drawing in drawings:
        for item in drawing.get("items", []):
            if not item:
                continue
            op = item[0]
            if op in {"l", "re"}:
                line_count += 1
    return line_count


def probe_page(page: fitz.Page, page_index: int, *, ocr_text_char_threshold: int, table_line_threshold: int) -> PageProbe:
    text = (page.get_text("text") or "").strip()
    text_char_count = len(text)
    table_line_count = _count_table_like_lines(page)
    needs_ocr = text_char_count < max(1, ocr_text_char_threshold)
    needs_hi_res = table_line_count >= max(1, table_line_threshold)
    return PageProbe(
        page_index=page_index,
        text_char_count=text_char_count,
        table_line_count=table_line_count,
        needs_ocr=needs_ocr,
        needs_hi_res=needs_hi_res,
    )


def probe_pages(
    pdf_bytes: bytes,
    *,
    settings: Settings | None = None,
    ocr_text_char_threshold: int | None = None,
    table_line_threshold: int | None = None,
) -> list[PageProbe]:
    """Return one probe per page (0-indexed) from PDF bytes."""
    if not pdf_bytes:
        return []

    cfg = settings or get_settings()
    ocr_threshold = (
        ocr_text_char_threshold
        if ocr_text_char_threshold is not None
        else int(cfg.INGESTION_OCR_TEXT_CHAR_THRESHOLD)
    )
    table_threshold = (
        table_line_threshold
        if table_line_threshold is not None
        else int(cfg.INGESTION_TABLE_LINE_THRESHOLD)
    )

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        return [
            probe_page(doc[page_index], page_index, ocr_text_char_threshold=ocr_threshold, table_line_threshold=table_threshold)
            for page_index in range(len(doc))
        ]
    finally:
        doc.close()


def _partition_params_for_route(route: PageRoute, *, enable_ocr: bool) -> tuple[str, bool, bool]:
    if route == PageRoute.TABLE_HI_RES:
        return "hi_res", enable_ocr, True
    if route == PageRoute.SCAN_OCR:
        return "fast", True, False
    return "fast", False, False


def resolve_routed_page(probe: PageProbe, settings: Settings) -> RoutedPage:
    table_allowed = bool(settings.INGESTION_ENABLE_TABLE_EXTRACTION)
    ocr_allowed = bool(settings.INGESTION_ENABLE_OCR)
    table_auto = bool(settings.INGESTION_ENABLE_TABLE_EXTRACTION_AUTO)
    ocr_auto = bool(settings.INGESTION_ENABLE_OCR_AUTO)

    if table_allowed and not table_auto:
        route = PageRoute.TABLE_HI_RES
        enable_ocr = ocr_allowed
    elif table_allowed and table_auto and probe.needs_hi_res:
        route = PageRoute.TABLE_HI_RES
        enable_ocr = ocr_allowed and (probe.needs_ocr if ocr_auto else True)
    elif ocr_allowed and (not ocr_auto or probe.needs_ocr):
        route = PageRoute.SCAN_OCR
        enable_ocr = True
    else:
        route = PageRoute.TEXT_FAST
        enable_ocr = False

    if not table_allowed and route == PageRoute.TABLE_HI_RES:
        route = PageRoute.SCAN_OCR if enable_ocr else PageRoute.TEXT_FAST
        enable_ocr = route == PageRoute.SCAN_OCR

    if not ocr_allowed:
        enable_ocr = False
        if route == PageRoute.SCAN_OCR:
            route = PageRoute.TEXT_FAST

    strategy, ocr_on, infer_tables = _partition_params_for_route(route, enable_ocr=enable_ocr)
    return RoutedPage(
        page_index=probe.page_index,
        route=route,
        enable_ocr=ocr_on,
        infer_tables=infer_tables,
        strategy=strategy,
    )


def build_route_plan(probes: list[PageProbe], settings: Settings) -> list[RoutedPage]:
    return [resolve_routed_page(probe, settings) for probe in probes]


def route_counts(pages: list[RoutedPage]) -> dict[str, int]:
    counts = {route.value: 0 for route in PageRoute}
    for page in pages:
        counts[page.route.value] += 1
    return counts


def resolve_parse_batch_size(
    *,
    settings: Settings,
    page_count: int,
    file_size_bytes: int,
    routed_pages: list[RoutedPage],
) -> int:
    base = max(1, int(settings.INGESTION_MAX_PAGES_PER_BATCH))
    heavy_doc = (
        file_size_bytes >= int(settings.INGESTION_HEAVY_FILE_SIZE_BYTES_THRESHOLD)
        or page_count >= int(settings.INGESTION_HEAVY_PAGE_COUNT_THRESHOLD)
    )
    expensive_pages = sum(
        1 for page in routed_pages if page.route in {PageRoute.SCAN_OCR, PageRoute.TABLE_HI_RES}
    )
    majority_expensive = page_count > 0 and expensive_pages > (page_count / 2)
    if heavy_doc or majority_expensive:
        return max(1, min(base, int(settings.INGESTION_HEAVY_MAX_PAGES_PER_BATCH)))
    return base


def group_parse_batches(routed_pages: list[RoutedPage], batch_size: int) -> list[ParseBatch]:
    if not routed_pages:
        return []

    size = max(1, int(batch_size))
    batches: list[ParseBatch] = []
    current: list[RoutedPage] = [routed_pages[0]]

    def _flush(group: list[RoutedPage]) -> None:
        head = group[0]
        batches.append(
            ParseBatch(
                start=head.page_index,
                end=group[-1].page_index + 1,
                route=head.route,
                strategy=head.strategy,
                enable_ocr=head.enable_ocr,
                infer_tables=head.infer_tables,
            )
        )

    for page in routed_pages[1:]:
        head = current[0]
        same_route = (
            page.route == head.route
            and page.strategy == head.strategy
            and page.enable_ocr == head.enable_ocr
            and page.infer_tables == head.infer_tables
        )
        if same_route and len(current) < size:
            current.append(page)
            continue
        _flush(current)
        current = [page]
    _flush(current)
    return batches
