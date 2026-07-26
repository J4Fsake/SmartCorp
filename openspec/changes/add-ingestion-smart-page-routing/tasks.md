## 1. Probe and routing module

- [x] 1.1 Add `pdf_page_probe.py` with `probe_pages`, route resolution, and batch grouping
- [x] 1.2 Add config: `INGESTION_ENABLE_OCR_AUTO`, `INGESTION_OCR_TEXT_CHAR_THRESHOLD`, `INGESTION_TABLE_LINE_THRESHOLD`, `INGESTION_HEAVY_MAX_PAGES_PER_BATCH`
- [x] 1.3 Add `PyMuPDF` to `requirements.txt`; align `INGESTION_MAX_PAGES_PER_BATCH` default to 5

## 2. Wire parse loop

- [x] 2.1 Extend `chunking_service.partition_document` with per-batch overrides
- [x] 2.2 Update `ingestion_service.ingest_pdf` Phase A: probe → route plan → grouped batches
- [x] 2.3 Wire `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO` and `INGESTION_HEAVY_*` thresholds

## 3. Production hardening

- [x] 3.1 Replace synthetic `ocr_ms` / `table_extract_ms` with wall-clock per route batch
- [x] 3.2 Fix Gemini embed `Retry-After: 0` handling (do not fall through to exponential backoff)
- [x] 3.3 Log and persist `route_plan` + `stage_timings` from Celery task

## 4. Tests

- [x] 4.1 Unit tests: probe thresholds, grouping, kill-switches, heavy batch size
- [x] 4.2 Integration tests: text-native vs scan vs legacy OCR kwargs
- [x] 4.3 Resilience regression (`test_ingestion_resilience.py`) with stub kwargs support

## 5. Documentation

- [x] 5.1 ADR-0013 + `adr/README.md`
- [x] 5.2 README §4.5, `docs/summary_retrieval.md`, main `openspec/specs/ingestion-resilience/spec.md`
- [x] 5.3 OpenSpec change artifacts (this folder)
