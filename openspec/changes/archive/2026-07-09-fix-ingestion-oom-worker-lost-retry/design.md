## Context

The Celery ingestion task `process_document_ingestion` runs on `ingestion_heavy` with `acks_late=True` and `reject_on_worker_lost=True`. When `partition_pdf` (whole-file, often `hi_res` + layout/OCR) exhausts worker memory, the OS sends SIGKILL. Python `except` in `ingestion_tasks.py` never runs, so `documents.status` stays `processing` and Celery redelivers indefinitely.

Today:

- `chunking_service.py` calls `partition_pdf` once on the whole file.
- `ingestion_service.py` does `pdf_bytes = file_stream.read()` then single `partition_document` call.
- Embed loop **upserts Qdrant incrementally** (batch 64) before `replace_document_citations_and_evidence`.
- `_cleanup_partial_writes` only sets `role_allowed=[]` — does **not** delete Qdrant points.
- `INGESTION_MAX_PAGES_PER_BATCH`, `INGESTION_RETRY_MAX_ATTEMPTS`, `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`, `INGESTION_WATCHDOG_SCAN_BATCH_SIZE` exist in config but are unwired.
- Celery Beat schedule not registered in `celery_app.py` (compose `beat` service exists but schedule must be wired).
- `INGESTION_RETRY_BASE_SECONDS` / `MAX_SECONDS` are unused (no `autoretry_for` on task).

**Status vocabulary:** `documents` → `pending` / `processing` / `ready` / `failed`; `ingestion_jobs` → running / succeeded / failed.

## Goals / Non-Goals

**Goals:**

- Reduce parse-stage OOM via physical PDF page subsets (`pypdf`).
- Cap worker-lost redeliveries with terminal `failed` without catching SIGKILL.
- Stale watchdog with stage-heartbeat (not `started_at` alone).
- All-or-nothing Qdrant + PG: defer writes until embed complete; delete points on failure.
- Testable acceptance criteria (call counts, Qdrant point count = 0 on failure).
- Document ops mitigations and v1 known gaps.

**Non-Goals:**

- Smart page routing / PyMuPDF (Phase 2).
- PostgreSQL schema changes for retry counters.
- Eliminating whole-file `read()` or embed-stage OOM in v1.
- Guaranteeing ingest **success** for every PDF (only terminal failure + reduced OOM frequency).
- New concurrency policy beyond existing worker/semaphore controls.

## Decisions

### D1 — Physical PDF slice per batch (not `starting_page_number` alone)

**Choice:** For each batch `[start, min(start + batch_size, page_count))`:

1. Use `pypdf` to extract pages into a new in-memory PDF (`BytesIO`).
2. Call `partition_pdf` on that subset only (no reliance on `starting_page_number` to truncate parse).
3. Offset `page_number` metadata on elements by `start` before merge.
4. Run batches **sequentially** (one `partition_pdf` at a time; no nested semaphore acquire).

**Rationale:** `unstructured` `starting_page_number` often still processes from that page to EOF — physical slice is the reliable RAM bound.

**Known v1 gap:** Parent PDF may still be loaded once via `file_stream.read()` for page count / slicing source. Document as ops risk for very large files (> `INGESTION_MAX_FILE_SIZE_BYTES`).

### D2 — Worker-lost counter: redelivery-only, fail-closed Redis

**Choice:**

- Key: `smartcope:ingestion:worker_lost:{document_id}`, TTL 24h.
- `INCR` **only** when `self.request.delivery_info.get('redelivered')` is true (worker-lost redelivery).
- Semantics: `INGESTION_RETRY_MAX_ATTEMPTS = N` caps **worker-lost redeliveries that run heavy work**. First delivery never increments. On each redelivery: `INCR` then if `count > N` → fail-fast (see delivery matrix in `proposal.md`). With `N=3`: first delivery + up to 3 redeliveries run heavy; 4th redelivery fails before download.
- First delivery (not redelivered): no increment.
- Catchable `except` failure: **delete** counter key (does not consume worker-lost budget).
- Success `ready`: delete counter key.
- **Fresh delivery counter read:** On non-redelivered enqueue, `GET` the counter (no `INCR`). If `count > INGESTION_RETRY_MAX_ATTEMPTS`, fail-fast like cap path — blocks manual re-enqueue while a poison-PDF counter is still hot (until 24h TTL or ops deletes the Redis key). Catchable failure or success clears the key so re-enqueue is allowed.
- Redis unavailable at INCR: **fail closed** — mark `failed`, log alert; do not run heavy work.
- Redis unavailable on first-delivery `GET`: **proceed** (no counter mutation on first delivery).

**Task entry order (mandatory):**

1. Load document + job from DB (minimal).
2. If redelivered → INCR/check cap → if over cap: mark `failed`, `return` success dict (ack message, no `raise`).
3. Set `processing` / job running.
4. Download + extract.

**Short-circuit ack:** Cap path MUST `return` (not `raise`) after persisting terminal `failed` so Celery acks and does not redeliver.

**Note:** Reuse env key `INGESTION_RETRY_MAX_ATTEMPTS` for v1; do **not** claim it controls Celery `autoretry_for` (not implemented). Future rename to `INGESTION_WORKER_LOST_MAX_DELIVERIES` is optional.

**`redelivered` reliability:** Primary signal is `delivery_info['redelivered']`. Validate with integration test against real Redis broker (not mock-only). Optional belt-and-suspenders fallback (v1 if tests show broker gaps): also treat as redelivery when `ingestion_jobs.started_at` is already set and job is not `succeeded` on a non-first delivery — document chosen behavior in implementation.

### D3 — Stale watchdog with stage heartbeat + Beat

**Choice:** `reconcile_stale_ingestion_jobs` on `maintenance` queue:

- Scan in batches of `INGESTION_WATCHDOG_SCAN_BATCH_SIZE` (default 100).
- Stale predicate: `documents.status = processing` AND `ingestion_jobs.status = running` AND `(now - job.updated_at) > INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS` — use job `updated_at` refreshed each stage transition / batch completion (heartbeat).
- Register Celery Beat: every 5 minutes. Deployed stacks MUST run the `beat` process (`docker-compose.yml` `beat` service).

**Rationale:** Long legitimate jobs that advance stages are not failed; stuck jobs without heartbeat are.

### D4 — Two-phase all-or-nothing persistence

**Phase A — Parse:** All page batches must succeed before chunk/embed begins.

**Phase B — Index:** Collect embed results in memory (or temp buffer); **defer** `qdrant.upsert_points` and `replace_document_citations_and_evidence` until all chunks embedded. Then single upsert + replace at end.

**On any failure** (parse, embed, or cap short-circuit with partial state):

- Call paginated `_delete_document_qdrant_payload(document_id)` — scroll/delete in a loop until no points remain (current `items.py` single scroll `limit=1000` is insufficient for large documents).
- Mark `failed` with batch/stage context.
- Do not rely on `update_document_role_allowed([])` alone.

**Task-start Qdrant cleanup:** Before parse, delete existing points for `document_id` **only** when `documents.status` is `pending`, `processing`, or `failed`. Do **not** delete when `ready` (guards against mistaken re-enqueue wiping a live index).

**Chunk boundaries:** Accept v1 trade-off that `create_chunks_by_title` across merged batches may split sections at batch edges — **known quality degradation at batch edges**; overlap/dedup deferred to Phase 2. Integration test MUST assert `page_number` 1..N and valid `block_id` on ≥10-page fixture; optional fixture with heading spanning batch boundary (e.g. pages 5–6) for citation-quality regression.

### D5 — Concurrency unchanged; document scale risk

Rely on `worker-heavy --concurrency=1`, `INGESTION_MAX_LOCAL_CONCURRENCY=2`, sequential batch loop. Document that scaling heavy worker replicas multiplies peak RAM; recommend `INGESTION_DISTRIBUTED_LIMIT_ENABLED` or host budget math when scaling.

## Risks / Trade-offs

- [Risk] Whole-file `read()` still holds full PDF bytes → Mitigation: document gap; enforce `INGESTION_MAX_FILE_SIZE_BYTES`; Phase 2 streaming.
- [Risk] 5-page `hi_res` batch still OOM → Mitigation: ops lowers `INGESTION_MAX_PAGES_PER_BATCH`; counter yields `failed` not infinite loop.
- [Risk] Deferred upsert increases peak RAM at embed phase (all vectors buffered until final upsert) → Mitigation: known gap documented in proposal; monitor; Phase 2 streaming/hybrid buffer by `INGESTION_EMBED_BATCH_SIZE`.
- [Risk] Head-of-line blocking ~N × OOM cycle on poison PDF → Mitigation: cap stops infinite loop; document max stall ≈ `N × avg_oom_cycle`.
- [Risk] Watchdog false positive if `updated_at` not refreshed → Mitigation: heartbeat on each batch + stage transition in implementation.
- [Risk] Redis fail-closed halts ingestion during Redis outage → Mitigation: alert; Redis required for Celery anyway.

## Migration Plan

1. Deploy code + Beat schedule; restart `worker-heavy`, `worker-maintenance`, and `beat` process.
2. Stuck `processing` docs: watchdog or manual fail.
3. No corpus re-ingestion.
4. Rollback: revert deploy; Redis keys expire via TTL.

## Open Questions

- Phase 2 change id for smart routing: `add-ingestion-smart-page-routing`.
- Adaptive batch shrink after worker-lost: defer to Phase 2 unless tests show need in v1.
