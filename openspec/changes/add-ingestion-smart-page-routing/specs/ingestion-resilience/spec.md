## ADDED Requirements

### Requirement: PDF parse stage SHALL route pages by content before physical batching

After loading PDF bytes and before `partition_pdf`, the pipeline MUST probe each page (PyMuPDF) and assign a route: `text_fast`, `scan_ocr`, or `table_hi_res`. Consecutive pages with identical partition parameters MUST be grouped into physical batches capped by adaptive batch size. Global kill-switches MUST override auto routing.

#### Scenario: Text-native PDF uses fast strategy without OCR

- **GIVEN** a PDF whose pages exceed `INGESTION_OCR_TEXT_CHAR_THRESHOLD` extractable text
- **WHEN** ingestion runs with `INGESTION_ENABLE_OCR_AUTO=true` and table auto enabled
- **THEN** `partition_pdf` is invoked with `strategy=fast` and Image OCR disabled for those pages
- **AND** `route_plan.route_counts.text_fast` equals the page count

#### Scenario: Global OCR disabled overrides scan pages

- **WHEN** a scanned PDF is ingested with `INGESTION_ENABLE_OCR=false`
- **THEN** no batch enables Image OCR

#### Scenario: Legacy table mode keeps always-hi_res

- **WHEN** `INGESTION_ENABLE_TABLE_EXTRACTION=true` and `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO=false`
- **THEN** every page batch uses `strategy=hi_res` with `infer_table_structure=true`

## MODIFIED Requirements

### Requirement: PDF parse stage SHALL use physical page subsets per batch

The ingestion pipeline MUST split PDFs into physical page subsets using `pypdf` (one in-memory PDF per batch) and MUST call `partition_pdf` on each subset only. Route grouping MAY merge fewer pages than `INGESTION_MAX_PAGES_PER_BATCH` when adjacent pages require different partition parameters.

#### Scenario: Scanned PDF uses OCR per batch

- **WHEN** a scanned PDF is ingested with `INGESTION_ENABLE_OCR=true` and `INGESTION_ENABLE_OCR_AUTO=true`
- **THEN** text-empty page subsets are parsed with `strategy=fast` and Image OCR enabled
- **AND** batching groups consecutive scan pages up to the adaptive batch size cap

### Requirement: Configuration knobs SHALL be env-overridable

The following settings MUST be honored at runtime:

- `INGESTION_ENABLE_OCR_AUTO` (default true)
- `INGESTION_OCR_TEXT_CHAR_THRESHOLD` (default 60)
- `INGESTION_TABLE_LINE_THRESHOLD` (default 8)
- `INGESTION_HEAVY_MAX_PAGES_PER_BATCH` (default 2)
- Existing ADR-0009 knobs unchanged

#### Scenario: Ops disables auto OCR for legacy always-OCR

- **WHEN** `INGESTION_ENABLE_OCR_AUTO=false` and `INGESTION_ENABLE_OCR=true`
- **THEN** every parse batch enables Image OCR regardless of probe
