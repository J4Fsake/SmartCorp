# ingestion-resilience Specification

## Purpose

Parse-stage page batching, worker-lost delivery cap with terminal `failed`, stale-job reconciliation, and all-or-nothing Qdrant/PG persistence for the Celery ingestion pipeline. Reduces OOM frequency on PDF parse and prevents infinite worker-lost redelivery loops; v1 does not guarantee ingest success for every PDF.

## Requirements

### Requirement: PDF parse stage SHALL use physical page subsets per batch

The ingestion pipeline MUST split PDFs into physical page subsets using `pypdf` (one in-memory PDF per batch) and MUST call `partition_pdf` on each subset only. The system MUST NOT rely on `starting_page_number` alone to limit parse RAM. Batches MUST run sequentially (at most one `partition_pdf` at a time per task).

`INGESTION_MAX_PAGES_PER_BATCH` (default 5) controls batch size.

#### Scenario: Twelve-page PDF uses three parse batches

- **WHEN** a 12-page PDF is ingested with `INGESTION_MAX_PAGES_PER_BATCH=5`
- **THEN** `partition_pdf` is invoked exactly 3 times on physical subsets of 5, 5, and 2 pages
- **AND** merged elements have `page_number` values covering 1 through 12 with no gaps or duplicates
- **AND** each subset is a separate `BytesIO` produced by `pypdf`, not the full source file

#### Scenario: Scanned PDF uses OCR per batch

- **WHEN** a scanned PDF is ingested with `INGESTION_ENABLE_OCR=true` and `INGESTION_ENABLE_OCR_AUTO=true`
- **THEN** text-empty page subsets are parsed with `strategy=fast` and Image OCR enabled
- **AND** batching groups consecutive scan pages up to the adaptive batch size cap

#### Scenario: Parse-stage scope and known v1 gaps

- **WHEN** documentation or ops review ingestion resilience scope
- **THEN** the contract states OOM reduction targets the **parse stage** (`partition_pdf`)
- **AND** whole-file `read()`, embed-stage OOM, and embed-phase RAM from deferred upsert are documented known gaps outside parse batching
- **AND** v1 does not guarantee ingest success for every PDF — only reduced OOM frequency and terminal `failed` via delivery cap

#### Scenario: Extreme hi_res batch may still OOM

- **WHEN** a batch of `INGESTION_MAX_PAGES_PER_BATCH` hi_res/OCR pages exceeds worker memory
- **THEN** the worker-lost delivery cap (separate requirement) eventually marks the document `failed`
- **AND** ops MAY lower `INGESTION_MAX_PAGES_PER_BATCH` without code change

#### Scenario: Known quality degradation at batch edges

- **WHEN** a section heading or paragraph spans a parse batch boundary (e.g. pages 5–6 with batch size 5)
- **THEN** v1 MAY split chunks at the boundary without overlap/dedup
- **AND** documentation states this as an accepted v1 trade-off (Phase 2 overlap optional)

### Requirement: Worker-lost deliveries SHALL be capped with terminal failed state

`INGESTION_RETRY_MAX_ATTEMPTS = N` caps worker-lost **redeliveries that run heavy work**. First delivery never increments the counter. On each redelivery: increment counter, then if `count > N` fail-fast without heavy work. See delivery matrix in `proposal.md`.

The Redis counter `smartcope:ingestion:worker_lost:{document_id}` MUST increment **only** when Celery reports `delivery_info['redelivered']` is true. First delivery MUST NOT increment. Catchable exception failures MUST delete the counter key. Successful `ready` MUST delete the counter key.

#### Scenario: Three OOM cycles then terminal fail on fourth redelivery

- **GIVEN** `INGESTION_RETRY_MAX_ATTEMPTS=3`
- **WHEN** the task runs once on first delivery (worker OOM) and is redelivered due to worker loss 4 times for the same `document_id`
- **THEN** heavy work (`download_file`, `partition_pdf`) runs on first delivery and redeliveries 1–3 only
- **AND** on redelivery 4 the task marks `documents.status=failed` and `ingestion_jobs.status=failed` before download
- **AND** `last_error` / `error_message` contains `worker_lost` or equivalent actionable text
- **AND** `partition_pdf` call count on redelivery 4 is 0
- **AND** the task returns successfully (acks message) without `raise` so Celery does not redeliver again

#### Scenario: Catchable failure does not consume worker-lost budget

- **WHEN** ingestion fails with a catchable exception (e.g. invalid file reference) on first delivery
- **THEN** the existing `except` path runs cleanup and marks `failed`
- **AND** the Redis worker-lost counter key for that `document_id` is deleted
- **AND** a subsequent manual re-enqueue of the same `document_id` starts with counter absent (fresh budget)

#### Scenario: Task entry order on cap path

- **WHEN** a redelivery would exceed `INGESTION_RETRY_MAX_ATTEMPTS`
- **THEN** the cap check runs before setting `documents.status=processing` and before file download
- **AND** the document transitions directly to `failed` from its prior state

#### Scenario: Redis unavailable at counter check

- **GIVEN** Redis connection fails when reading or incrementing the worker-lost key
- **WHEN** `process_document_ingestion` starts
- **THEN** the task marks `failed` with an error indicating Redis unavailable (fail closed)
- **AND** heavy work does not run

#### Scenario: Redelivered flag validated on real broker

- **GIVEN** Celery worker connected to the production Redis broker
- **WHEN** a task is redelivered after simulated worker loss
- **THEN** `delivery_info['redelivered']` is true on the redelivery
- **AND** the worker-lost counter increments accordingly (integration test, not mock-only)

### Requirement: Stale processing jobs SHALL be reconciled by stage-heartbeat watchdog

A maintenance task `reconcile_stale_ingestion_jobs` on the `maintenance` queue MUST run on a Celery Beat schedule (every 5 minutes). It MUST scan jobs in batches of `INGESTION_WATCHDOG_SCAN_BATCH_SIZE` (default 100).

A job is stale when: `documents.status=processing`, `ingestion_jobs.status=running`, and `(now - ingestion_jobs.updated_at) > INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS` (default 1800). `updated_at` MUST be refreshed on each stage transition and after each completed parse batch (heartbeat).

#### Scenario: Stale job without heartbeat is failed

- **WHEN** a document is `processing`, its job is `running`, and `updated_at` has not changed for longer than `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`
- **THEN** `reconcile_stale_ingestion_jobs` marks document and job `failed`
- **AND** `last_error` / `error_message` indicates stale processing timeout

#### Scenario: Legitimate long job with heartbeat is not failed

- **GIVEN** a job at `extract` stage with `updated_at` refreshed at least every 5 minutes during batch progress
- **WHEN** elapsed wall time exceeds 1800 seconds but `(now - updated_at) < INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`
- **THEN** status remains `processing`

### Requirement: Ingestion persistence SHALL be all-or-nothing across parse and index phases

**Phase A:** All page-batch parses MUST complete before chunk/embed begins.

**Phase B:** Qdrant `upsert_points` and PostgreSQL `replace_document_citations_and_evidence` MUST run only after all chunks are embedded (defer incremental upsert during embed loop).

On failure at any point, cleanup MUST delete all Qdrant points for `document_id` via paginated scroll/delete (not a single scroll with fixed limit), not only clear `role_allowed`. Terminal `failed` documents MUST have Qdrant point count 0 for that `document_id`.

#### Scenario: Failure at parse batch 2 of 3

- **GIVEN** a PDF requiring 3 parse batches
- **WHEN** batch 2 raises an error
- **THEN** `documents.status` and `ingestion_jobs.status` are `failed`
- **AND** `error_message` / `last_error` includes batch index context
- **AND** Qdrant scroll/filter for `document_id` returns 0 points
- **AND** PostgreSQL citation count for `document_id` is 0

#### Scenario: Successful ingest has consistent Qdrant and PG

- **WHEN** ingestion completes successfully
- **THEN** `documents.status=ready`
- **AND** Qdrant points and PG citations exist for the document with matching `page_number` / `block_id` metadata on a ≥10-page test fixture

#### Scenario: Other documents continue after poison PDF fails

- **WHEN** one document reaches `failed` via delivery cap or parse error
- **THEN** the `ingestion_heavy` queue continues processing other documents
- **AND** the host is not in an infinite OOM redelivery loop for that `document_id`

### Requirement: Configuration knobs SHALL be env-overridable

The following settings MUST be honored at runtime:

- `INGESTION_MAX_PAGES_PER_BATCH` (default 5)
- `INGESTION_RETRY_MAX_ATTEMPTS` (default 3) — max worker-lost redeliveries that run heavy work per `document_id`
- `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS` (default 1800)
- `INGESTION_WATCHDOG_SCAN_BATCH_SIZE` (default 100)

#### Scenario: Ops lowers batch size

- **WHEN** `INGESTION_MAX_PAGES_PER_BATCH` is set to 2 in environment
- **THEN** the next ingestion job uses batch size 2 without code deploy

### Requirement: Re-ingest path SHALL delete prior Qdrant payload before parse

- **WHEN** ingestion starts for a `document_id` with `documents.status` in (`pending`, `processing`, `failed`)
- **THEN** any existing Qdrant points for that `document_id` are deleted idempotently before parse begins (paginated delete; same semantics as upload/reclaim flows)

- **WHEN** ingestion is invoked for a `document_id` with `documents.status=ready`
- **THEN** the task MUST NOT delete Qdrant points at start (guard against mistaken re-enqueue)

#### Scenario: Retry after failed ingest has clean slate

- **WHEN** a failed document is re-enqueued for ingestion
- **THEN** Qdrant point count for `document_id` is 0 before the first `partition_pdf` call of the new attempt

#### Scenario: Large document cleanup paginates Qdrant scroll

- **GIVEN** a `document_id` with more than 1000 Qdrant points
- **WHEN** ingestion cleanup or task-start delete runs
- **THEN** all points for that `document_id` are removed (paginated scroll until empty)

### Requirement: PDF parse stage SHALL route pages by content before physical batching

After loading PDF bytes and before `partition_pdf`, the pipeline MUST probe each page (PyMuPDF) and assign a route: `text_fast`, `scan_ocr`, or `table_hi_res`. Consecutive pages with identical partition parameters MUST be grouped into physical batches capped by adaptive batch size. Global kill-switches MUST override auto routing: `INGESTION_ENABLE_OCR=false` disables OCR; `INGESTION_ENABLE_TABLE_EXTRACTION=false` disables `hi_res`; `INGESTION_ENABLE_OCR_AUTO=false` with OCR enabled forces legacy always-OCR; `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO=false` with table extraction enabled forces legacy always-`hi_res`.

`INGESTION_OCR_TEXT_CHAR_THRESHOLD` (default 60) controls OCR routing when auto OCR is enabled. Heavy documents (`INGESTION_HEAVY_*`) or a majority of expensive routes MUST use `INGESTION_HEAVY_MAX_PAGES_PER_BATCH` (default 2). Stage timings `ocr_ms` and `table_extract_ms` MUST reflect wall-clock per route batch.

#### Scenario: Text-native PDF uses fast strategy without OCR

- **GIVEN** a PDF whose pages exceed `INGESTION_OCR_TEXT_CHAR_THRESHOLD` extractable text
- **WHEN** ingestion runs with `INGESTION_ENABLE_OCR_AUTO=true` and table auto enabled
- **THEN** `partition_pdf` is invoked with `strategy=fast` and Image OCR disabled for those pages
- **AND** `route_plan.route_counts.text_fast` equals the page count

#### Scenario: Global OCR disabled overrides scan pages

- **WHEN** a scanned PDF is ingested with `INGESTION_ENABLE_OCR=false`
- **THEN** no batch enables Image OCR
- **AND** routes fall back to `text_fast` where `hi_res` is also disabled

#### Scenario: Legacy table mode keeps always-hi_res

- **WHEN** `INGESTION_ENABLE_TABLE_EXTRACTION=true` and `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO=false`
- **THEN** every page batch uses `strategy=hi_res` with `infer_table_structure=true` regardless of probe
