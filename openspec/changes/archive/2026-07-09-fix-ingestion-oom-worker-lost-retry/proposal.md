## Why

Ingestion jobs can stall indefinitely when a PDF triggers worker OOM during `hi_res`/OCR parsing. Celery requeues the task forever (`acks_late=True`, `reject_on_worker_lost=True`) because SIGKILL bypasses Python exception handling, so documents never reach terminal `failed` or `ready`. Uploaders see perpetual `processing`; Q&A users never get retrieval hits; ops must manually restart workers while host RAM degrades.

Config knobs for batching (`INGESTION_MAX_PAGES_PER_BATCH`) and delivery caps (`INGESTION_RETRY_MAX_ATTEMPTS`) already exist but are unwired. This change fixes the **correctness** bug (infinite loop + unreachable `failed`) and **reduces OOM frequency** on the parse stage — it does not guarantee ingest success for every PDF.

**Status vocabulary (contract):** `documents` → `pending` / `processing` / `ready` / `failed`; `ingestion_jobs` → running / succeeded / failed (per `ingestion_tasks.py`). Do not use `running` / `COMPLETED` from legacy checklists.

## What Changes

- **Page batching (parse stage):** Each batch = `pypdf` physical page subset written to a separate `BytesIO` → `partition_pdf` on that subset only (not `starting_page_number` alone). Default batch size 5 (`INGESTION_MAX_PAGES_PER_BATCH`).
- **Worker-lost delivery cap:** Redis counter increments **only** on Celery redelivery (`delivery_info['redelivered']`); when counter exceeds `INGESTION_RETRY_MAX_ATTEMPTS` (default 3) on a redelivery, mark `failed` and `return` (ack) — no download, no `processing` flip on cap path. See delivery matrix below.
- **Stale processing watchdog:** Maintenance task with stage-heartbeat predicate + `INGESTION_WATCHDOG_SCAN_BATCH_SIZE`; Celery Beat schedule every 5 minutes.
- **All-or-nothing persistence:** Complete all page-batch parses before embed; defer Qdrant upsert and PG citation replace until end of embed phase; on failure call paginated `_delete_document_qdrant_payload` (not `role_allowed=[]` only). At task start, delete prior Qdrant points **only** when `document.status` is `pending`, `processing`, or `failed` — never when `ready`.
- **Dependency:** Explicit `pypdf` in `requirements.txt`.
- **Ops documentation:** Env vars, optional worker `mem_limit` example, known v1 gaps (whole-file `read()`, embed-stage OOM).

**Worker-lost delivery matrix** (`INGESTION_RETRY_MAX_ATTEMPTS=3`):

| Delivery # | `redelivered` | Counter after `INCR` | Behavior |
|------------|---------------|----------------------|----------|
| 1 (first) | false | — (no increment) | Run heavy work (download + parse) |
| 2 | true | 1 | Run heavy work |
| 3 | true | 2 | Run heavy work |
| 4 | true | 3 | Run heavy work |
| 5 | true | 4 (> 3) | Fail-fast: mark `failed`, `return` ack — no heavy work |

First delivery always runs without incrementing. Each worker-lost redelivery increments the counter **before** heavy work. Cap triggers when `count > N` after increment on a redelivery. Catchable Python failures delete the counter (fresh budget on re-enqueue).

**v1 scope limits (explicit):**

- OOM bound targets **parse stage** (`partition_pdf`); whole-file `pdf_bytes = file_stream.read()` is a **known gap** — counter cap still yields terminal `failed`.
- **Defer upsert** (all-or-nothing index) may **increase embed-phase peak RAM** (all chunk vectors held in memory until final upsert). Large documents (e.g. thousands of chunks × 768-dim) can OOM at embed — out of parse-batching scope; counter cap still yields terminal `failed`.
- Batch of 5 `hi_res` pages may still OOM on extreme scans; v1 guarantees **terminal failure**, not success for every PDF.
- **Batch-edge chunk quality:** `create_chunks_by_title` across merged parse batches may split sections at page-batch boundaries — possible citation semantic drift; overlap/dedup deferred to Phase 2.

**Out of scope (v1):** Smart page routing (Phase 2); `mem_limit` or disable-OCR as sole fix; corpus re-ingestion; renaming `INGESTION_RETRY_MAX_ATTEMPTS` env key (semantics clarified in spec instead).

## Capabilities

### New Capabilities

- `ingestion-resilience`: Parse-stage page batching, worker-lost delivery cap with terminal `failed`, stale-job reconciliation, and all-or-nothing Qdrant/PG persistence for the Celery ingestion pipeline.

### Modified Capabilities

- (none — no existing specs in `openspec/specs/`; terminal `failed` behavior affects document list / Q&A availability but is covered under `ingestion-resilience`)

## Impact

- `server/app/services/chunking_service.py` — physical PDF slice + per-subset `partition_pdf`
- `server/app/services/ingestion_service.py` — batch parse loop; defer Qdrant upsert to end of embed phase
- `server/app/tasks/ingestion_tasks.py` — redelivery-only Redis counter; pre-flight fail-fast ordering; improved cleanup
- `server/app/routers/items.py` (or shared Qdrant helper) — paginated `_delete_document_qdrant_payload` reused in ingestion cleanup
- New maintenance task + Celery Beat entry in `celery_app.py`; `docker-compose.yml` `beat` service must be running in deployed stacks
- `server/app/core/config.py` — wire `INGESTION_MAX_PAGES_PER_BATCH`, `INGESTION_RETRY_MAX_ATTEMPTS`, `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`, `INGESTION_WATCHDOG_SCAN_BATCH_SIZE`
- Redis — `smartcope:ingestion:worker_lost:{document_id}` (TTL 24h)
- Tests — measurable ACs per `specs/ingestion-resilience/spec.md` and `tasks.md` §6 (mirror)
