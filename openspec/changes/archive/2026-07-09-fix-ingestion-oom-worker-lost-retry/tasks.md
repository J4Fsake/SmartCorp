## 1. Dependencies

- [x] 1.1 Add explicit `pypdf` dependency to `server/requirements.txt`
- [x] 1.2 Add Redis helper for worker-lost counter keys (reuse Celery broker URL); implement fail-closed on connection error

## 2. Page batching — physical PDF slice (parse stage)

- [x] 2.1 Implement `pypdf` helper: page count + extract pages `[start, end)` into standalone `BytesIO` PDF per batch
- [x] 2.2 Update `chunking_service.partition_document` (or wrapper) to call `partition_pdf` on each physical subset only — **not** `starting_page_number` alone
- [x] 2.3 Loop batches sequentially in `ingestion_service.ingest_pdf`; offset `page_number` metadata by batch start index before merge
- [x] 2.4 Wire `INGESTION_MAX_PAGES_PER_BATCH` from settings (default 5)
- [x] 2.5 Ensure batch loop does not acquire `_extraction_guard` semaphore concurrently (one parse at a time)
- [x] 2.6 Document v1 gaps: whole-file `read()` loads full PDF bytes; embed-stage OOM and deferred-upsert embed RAM spike out of parse-batching scope

## 3. All-or-nothing persistence (parse + index)

- [x] 3.1 Phase A: complete all page-batch parses before chunk/embed begins
- [x] 3.2 Phase B: defer `qdrant.upsert_points` until all chunks embedded; single upsert + `replace_document_citations_and_evidence` at end (replace incremental embed-loop upsert)
- [x] 3.3 Replace `_cleanup_partial_writes` to call paginated `_delete_document_qdrant_payload` (extract shared helper; scroll/delete loop until no points — fix `limit=1000` single-scroll gap in `items.py`)
- [x] 3.4 On ingestion task start (before parse): idempotent delete existing Qdrant points for `document_id` **only** when `documents.status` is `pending`, `processing`, or `failed` — skip when `ready`
- [x] 3.5 Refresh `ingestion_jobs.updated_at` on each stage transition and after each completed parse batch (watchdog heartbeat)

## 4. Worker-lost delivery cap

- [x] 4.1 Implement counter key `smartcope:ingestion:worker_lost:{document_id}` with TTL 24h
- [x] 4.2 `INCR` only when `request.delivery_info.get('redelivered')` is true; first delivery does not increment
- [x] 4.3 Task order: load doc/job → redelivery INCR/check → if `count > INGESTION_RETRY_MAX_ATTEMPTS`: mark `failed`, `return` (ack), no download, no `processing`
- [x] 4.4 Delete counter key on successful `ready`; delete key on catchable `except` failure path
- [x] 4.5 Redis unavailable: fail closed — mark `failed`, log alert, no heavy work
- [ ] 4.6 (Optional belt-and-suspenders) If integration test shows `redelivered` unreliable, add fallback redelivery detection per design D2 note

## 5. Stale processing watchdog

- [x] 5.1 Implement `reconcile_stale_ingestion_jobs` on `maintenance` queue using `INGESTION_WATCHDOG_SCAN_BATCH_SIZE`
- [x] 5.2 Stale predicate: `processing` + job `running` + `(now - job.updated_at) > INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`
- [x] 5.3 Register Celery Beat schedule in `celery_app.py` (every 5 minutes)
- [x] 5.4 Verify `docker-compose.yml` `beat` service is documented in README; confirm Beat schedule registered in `celery_app.py` on deploy

## 6. Tests (measurable AC)

- [x] 6.1 **Delivery cap:** Given `INGESTION_RETRY_MAX_ATTEMPTS=3`, first delivery + 3 redeliveries run heavy; 4th redelivery → `failed` before download, `partition_pdf` call count = 0, `error_message`/`last_error` contains `worker_lost`, task returns without raise
- [x] 6.1b **Redelivered on real broker:** Integration test (Redis broker, not mock-only) confirms `delivery_info['redelivered']` true after worker-lost redelivery and counter increments
- [x] 6.2 **Page batch merge:** Given 12-page PDF fixture, `INGESTION_MAX_PAGES_PER_BATCH=5` → exactly 3 `partition_pdf` calls, `page_number` 1–12 present, `block_id` format valid (`test_ingestion_pipeline` style)
- [x] 6.3 **All-or-nothing:** Inject failure at parse batch 2 → Qdrant point count = 0, PG citations = 0, `failed` status
- [x] 6.3b **Paginated delete:** Mock >1000 Qdrant points for `document_id` → cleanup removes all points
- [x] 6.3c **Delete-at-start guard:** When `documents.status=ready`, task start does not delete Qdrant points
- [x] 6.4 **Catchable fail resets counter:** First-delivery exception → counter deleted; re-enqueue allowed
- [x] 6.5 **Watchdog positive:** Fake clock / stale `updated_at` → `failed` with timeout message
- [x] 6.6 **Watchdog negative:** `updated_at` refreshed within window → remains `processing`
- [x] 6.7 **Redis down:** Mock Redis error at INCR → `failed`, no `partition_pdf`
- [x] 6.8 Run ingestion test suite regression (`test_ingestion_pipeline.py` and neighbors)
- [x] 6.9 **(Recommended)** Batch-boundary citation: fixture with heading spanning pages 5–6 (`INGESTION_MAX_PAGES_PER_BATCH=5`) — document observed chunk behavior; fail only if regression vs baseline

## 7. Ops and documentation

- [x] 7.1 Document env vars: `INGESTION_MAX_PAGES_PER_BATCH`, `INGESTION_RETRY_MAX_ATTEMPTS` (worker-lost semantics; fresh enqueue blocked while counter > max), `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`, `INGESTION_WATCHDOG_SCAN_BATCH_SIZE`
- [x] 7.2 Add optional `mem_limit` comment on `worker-heavy` in `docker-compose.yml`
- [x] 7.3 Note Phase 2: smart routing + PyMuPDF; optional `INGESTION_WORKER_LOST_MAX_DELIVERIES` rename
- [x] 7.4 Document head-of-line stall bound ≈ `MAX_ATTEMPTS × avg_oom_cycle` and scale-out RAM math
