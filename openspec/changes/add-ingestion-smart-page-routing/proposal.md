## Why

ADR-0009 physical page batching bounds parse RAM but every page still uses the same global `hi_res` + OCR path when table extraction and OCR are enabled. Text-native Vietnamese/English PDFs pay Detectron2 and Tesseract cost on every page (~5+ minutes for a ~550KB ebook is expected). Config knobs `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO` and `INGESTION_HEAVY_*` existed but were unwired.

This change adds **cheap per-page classification (PyMuPDF)** before physical batching so each subset calls `partition_pdf` with the minimum strategy/OCR/table settings that page content needs, while preserving ADR-0009 resilience contracts.

## What Changes

- **Page probe:** PyMuPDF extracts text char count and table-like line signals per page.
- **Route plan:** Assign `text_fast`, `scan_ocr`, or `table_hi_res` with global kill-switch precedence.
- **Grouped parse:** Consecutive same-route pages batched up to adaptive size (`INGESTION_HEAVY_*` shrinks batches for heavy/scan-majority docs).
- **`partition_document` overrides:** Per-batch `strategy`, `enable_ocr`, `infer_tables`.
- **Production hardening:** Real wall-clock `ocr_ms` / `table_extract_ms`; Gemini embed 429 honors `Retry-After: 0`; structured `route_plan` logging.
- **Dependency:** `PyMuPDF` in `requirements.txt` (probe only; `pypdf` remains for physical slice).

**Out of scope:** LlamaParse; whole-file streaming; batch-boundary overlap; upload UI force-OCR; Celery concurrency change.

## Capabilities

### Modified Capabilities

- `ingestion-resilience`: Smart page routing before physical batching; adaptive batch size; observability payload.

## Impact

- `server/app/services/pdf_page_probe.py` (new)
- `server/app/services/ingestion_service.py`, `chunking_service.py`
- `server/app/services/gemini_client.py` (`Retry-After: 0` fix)
- `server/app/tasks/ingestion_tasks.py` (route summary logging + stage output)
- `server/app/core/config.py`
- `adr/0013-ingestion-smart-page-routing.md`
- Tests: `test_pdf_page_probe.py`, `test_ingestion_smart_routing.py`; resilience regression updated
