## Context

ADR-0009 introduced physical PDF subsets and sequential `partition_pdf` calls. Global flags still forced `hi_res` + OCR on all pages when enabled. Operators could not benefit from `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO` or heavy-document batch tuning.

## Goals / Non-Goals

**Goals:**

- Route pages by content before batching (text vs scan vs table).
- Wire `INGESTION_ENABLE_OCR_AUTO`, `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO`, `INGESTION_HEAVY_*`.
- Preserve ADR-0009: sequential batches, deferred upsert, worker-lost cap, whole-file `read()` gap documented.
- Real parse-stage timings and embed 429 retry semantics.

**Non-Goals:**

- LlamaParse; streaming probe; chunk overlap at batch edges; schema migrations.

## Decisions

### D1 — PyMuPDF probe (not pypdf)

**Choice:** `fitz.open(stream=pdf_bytes)` once; per page: `get_text("text")` char count, `get_drawings()` line count for table heuristic.

**Thresholds:** `INGESTION_OCR_TEXT_CHAR_THRESHOLD` (default 60); `INGESTION_TABLE_LINE_THRESHOLD` (default 8). Prefer table recall over speed when auto table routing is on.

### D2 — Route precedence

1. `INGESTION_ENABLE_TABLE_EXTRACTION=false` → never `hi_res`.
2. `INGESTION_ENABLE_OCR=false` → never OCR.
3. `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO=false` + table on → legacy always `hi_res`.
4. `INGESTION_ENABLE_OCR_AUTO=false` + OCR on → legacy always OCR.
5. Else per-page probe signals.

### D3 — Batch grouping

Group consecutive pages with identical `(route, strategy, enable_ocr, infer_tables)`. Cap group size with `resolve_parse_batch_size()`:

- Base: `INGESTION_MAX_PAGES_PER_BATCH` (default 5).
- Heavy when file size ≥ `INGESTION_HEAVY_FILE_SIZE_BYTES_THRESHOLD` OR page count ≥ `INGESTION_HEAVY_PAGE_COUNT_THRESHOLD` OR majority pages are `scan_ocr`/`table_hi_res` → `INGESTION_HEAVY_MAX_PAGES_PER_BATCH` (default 2).

### D4 — Observability

Log `[ingestion][route] route_counts=... batch_count=... strategy_per_batch=...`. Celery task persists extract-stage `output_json` on `ingestion_job_stages` with `route_plan` + `stage_timings`.

### D5 — Timings

`pdf_read_ms` = total Phase A wall clock. `ocr_ms` / `table_extract_ms` = sum of per-batch wall clock for matching routes (replaces synthetic chunk-count multipliers).

## Risks

- Table heuristic false positives → extra `hi_res` on some text pages (acceptable v1).
- Blank test/minimal PDFs route to `scan_ocr` — tests stubs must accept partition kwargs.
