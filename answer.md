# Ingestion OOM & Worker-Lost Retry — Answers

**Change:** `fix-ingestion-oom-worker-lost-retry`  
**Prepared for:** OpenSpec artifact generation → Beads epic (after **Go!**)  
**Sources:** `review.md`, `ingestion-oop-retry-checklist.md`, codebase survey (2026-06-27)

This document answers every checklist item, resolves all `NEEDS SIGN-OFF` decisions, and explains the rationale so `proposal.md` / `design.md` / `tasks.md` can be generated without guessing.

---

## Interview sign-off

| # | Question | Answered | Signed off |
|---|----------|----------|------------|
| 1 | Problem & pain | [x] | [x] |
| 2 | Happy path | [x] | [x] |
| 3 | Critical edge case | [x] | [x] |
| 4 | Dependencies | [x] | [x] |
| 5 | Definition of Done | [x] | [x] |

---

## 1. Problem & pain — What does this solve for users?

**Question:** Tính năng này giải quyết vấn đề hay nỗi đau gì cho người dùng?

### Who is affected

- [x] **Admin / uploader** — uploads a document and sees the job stuck in `processing` indefinitely  
- [x] **End user (Q&A)** — cannot get answers from documents that never finish ingesting  
- [x] **Dev / Ops** — must kill workers, clear queues, or restart Docker manually; machine slows or freezes from repeated OOM  

**Why:** All three personas hit the same failure mode. Uploaders see `processing` forever; Q&A users never get retrieval hits from that `document_id`; ops sees `ForkPoolWorker-N` SIGKILL loops and host RAM pressure.

### What they see

- [x] Celery worker logs: `ForkPoolWorker-N` dies with signal 9 (SIGKILL) during PDF parse (`hi_res` + layout/OCR)  
- [x] Same document re-queued endlessly (`reject_on_worker_lost=True` + `acks_late=True`)  
- [x] UI: document / ingestion job never reaches `failed` or `ready`  
- [x] Host RAM pressure worsens each retry cycle  

**Evidence:** `process_document_ingestion` uses `acks_late=True` and `reject_on_worker_lost=True` with no delivery cap (`ingestion_tasks.py:130–135`). Terminal `failed` is only set inside `except Exception` (`ingestion_tasks.py:220–242`), which never runs on SIGKILL.

### Root cause (technical)

- [x] OOM from rasterizing all pages at once (`partition_pdf` single strategy per file) — peak RAM ∝ page count × resolution, not file size  
- [x] SIGKILL is not catchable in Python → `except` in `ingestion_tasks.py` never runs → no `failed` transition  
- [x] Worker-lost requeue has **no retry cap** → infinite loop for deterministically OOM-ing files  

**Evidence:**

- `chunking_service.py:74–83` picks one `strategy` for the whole file and calls `partition_pdf` once with no page range.
- `ingestion_service.py:252–257` reads the entire PDF into memory, then partitions in one shot.
- `INGESTION_MAX_PAGES_PER_BATCH=5` exists in `config.py:73` but is **not referenced anywhere in code** — batching is planned config, not implemented behavior.
- `INGESTION_RETRY_MAX_ATTEMPTS=3` exists (`config.py:46`) but is **not wired** to worker-lost requeue.

### Severity

- [x] **High** — one bad PDF can block or degrade the entire ingestion pipeline and host  
- [x] Not limited to “large files”; a small (e.g. 1.3 MB) multi-page PDF can trigger OOM under 4 GB Docker limit  

**Why:** `worker-heavy` runs `ingestion_heavy` at `--concurrency=1`, so one poison PDF monopolizes the heavy queue. Each requeue reloads YOLOX + hi_res rasterization, amplifying RAM pressure even when file size is small.

### Final answer

Admins and the system suffer when ingestion jobs never complete: workers OOM on the `hi_res`/OCR path, Celery requeues forever, documents stay `processing`, and repeated OOM cycles degrade the whole machine. End users lose access to knowledge from those documents.

### Notes / overrides

**Signed off.** No overrides. Status vocabulary in code is `processing` / `ready` / `failed` (not `running` / `COMPLETED`); OpenSpec artifacts should use the actual enum values from `ingestion_tasks.py`.

---

## 2. Happy path — User action & system response

**Question:** Happy path cụ thể: Người dùng thực hiện thao tác gì và hệ thống phản hồi gì?

### User flow

- [x] Admin uploads a PDF (any mix of text, tables, or scanned pages) via the existing upload UI / API  
- [x] System enqueues ingestion on Celery (`ingestion_heavy` queue)  
- [x] Admin sees job progress → terminal state (`ready` or explicit `failed` with reason)  

### System behavior (target)

- [x] **Page batching:** PDF processed in batches (`INGESTION_MAX_PAGES_PER_BATCH=5` default) so peak RAM is bounded per batch, not whole file  
- [ ] **Optional routing (phase 2):** cheap per-page classification routes most pages to `fast`, only scan/table pages to `hi_res`/OCR — **out of v1 scope** (see scope decision below)  
- [x] Ingestion completes: chunks embedded, Qdrant + PostgreSQL updated, document status `ready`  
- [x] UI reflects success within normal SLA (no manual worker restart)  

### On recoverable failure

- [x] Transient errors use existing retry logic with bounded attempts  
- [x] After max worker-lost / OOM retries, document marked **`failed`** with actionable error (e.g. “ingestion failed after 3 worker crashes — document may exceed memory limits”)  
- [x] Queue drains; other documents continue ingesting  

### Final answer

Admin uploads a document → worker ingests in page batches with bounded RAM → job completes and appears searchable in Q&A. If the file cannot be processed safely, the job fails clearly once (after capped retries), not silently forever.

### Scope decisions (resolves NEEDS SIGN-OFF)

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Default batch size | **5** (`INGESTION_MAX_PAGES_PER_BATCH`) | Already in config; matches `review.md` RAM bound (~5 hi_res pages at a time). Tunable via env without code change. |
| Smart page routing in v1? | **No — Phase 2** | Batching alone fixes the correctness bug (OOM ceiling). Routing optimizes average cost/speed but adds heuristic risk and a new dependency. Ship batching + retry cap first per `review.md` recommendation. |
| Worker-lost retry default N | **3** (`INGESTION_RETRY_MAX_ATTEMPTS`) | Setting already exists; reuse one knob for catchable retries and worker-lost cap to avoid config sprawl. |

### Notes / overrides

**Signed off.** v1 = **page batching + worker-lost retry cap + stale-job safety net**. Smart routing deferred to Phase 2 OpenSpec change.

---

## 3. Critical edge case

**Question:** Edge case (trường hợp biên) nào quan trọng nhất cần phải xử lý?

### Priority edge cases

- [x] **Worker-lost infinite retry loop** (highest priority)  
- [x] **SIGKILL / OOM uncatchable** — failure detected outside task `try/except`  
- [x] **All pages need `hi_res`** — batching alone must still cap RAM  
- [x] **Scanned PDF (no text layer)** — OCR path per batch, not whole file at once  
- [x] **Concurrent ingestion** — see decision below  
- [x] **Partial batch failure** — fail document cleanly, no orphan vectors  

### Final answer

The most critical edge case is **deterministic OOM + unbounded worker-lost requeue**: the same document kills the worker repeatedly, never hits Python exception handling, and blocks operational trust. Second: **every-page-`hi_res` PDFs** still OOM if batching is not enforced.

### Per-edge-case handling (design intent)

| Edge case | v1 handling | Why |
|-----------|-------------|-----|
| Worker-lost loop | Redis delivery counter per `document_id` checked at task start; at cap → mark `failed`, do not reprocess | SIGKILL bypasses `except`; must gate **before** heavy work |
| SIGKILL / OOM | Same counter + **stale processing watchdog** on `maintenance` queue using `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS` (1800s) | Belt-and-suspenders: counter stops fast loops; watchdog catches counter bugs or Redis loss |
| All-page hi_res | Page batches of 5 via `partition_pdf` page-range calls | Routing-only fix is insufficient (`review.md`); batching is the hard RAM ceiling |
| Scanned PDF | Keep `INGESTION_ENABLE_OCR=true`; batching applies to OCR/hi_res pages too | No global OCR disable required for v1 |
| Concurrent ingestion | **No new concurrency limit in v1 code.** Rely on: `worker-heavy --concurrency=1`, `INGESTION_MAX_LOCAL_CONCURRENCY=2`, `_extraction_guard` semaphore | Already limits parallel extraction within a worker. Optional ops: enable `INGESTION_DISTRIBUTED_LIMIT_ENABLED` + Docker `mem_limit` (documented, not sole fix) |
| Partial batch failure | On any batch error: rollback via existing `_cleanup_partial_writes`, set `failed` with batch context in `error_message` / `last_error` | Qdrant upserts happen after full parse today; batching implementation should **not** upsert until all batches succeed, preserving current all-or-nothing semantics |

### Notes / overrides

**Signed off.** Concurrent ingestion does not need a new DB field or queue policy in v1; document `mem_limit` in compose as ops guidance only.

---

## 4. Dependencies — Existing DB tables & functionality

**Question:** Tính năng này có phụ thuộc (depend on) bảng database hoặc chức năng nào sẵn có không?

### Database (verified against `docs/database_overall_v2.md`)

- [x] `documents` — `status` (`pending` → `processing` → `ready` / `failed`), `error_message`  
- [x] `document_versions` — **not in v1 schema**; code passes `document_version_id=str(document.id)` as a snapshot string, not a separate table  
- [x] Chunks — **Qdrant points**, not a PostgreSQL `chunks` table  
- [x] `ingestion_jobs` — `status`, `current_stage`, `last_error`, `started_at`, `finished_at`  
- [x] `document_citations` / evidence tables — written on successful ingest via `replace_document_citations_and_evidence`  
- [x] **No new PostgreSQL tables** for retry counter  

### Retry counter storage (resolves NEEDS SIGN-OFF)

**Choice: Redis** (broker/backend already `redis://` per `config.py`).

| Option | Verdict | Why |
|--------|---------|-----|
| Redis key `smartcope:ingestion:worker_lost:{document_id}` | **Selected** | No migration; TTL-able; same infra as Celery; fast increment on task start |
| PostgreSQL column on `ingestion_jobs` | Rejected for v1 | Schema change + race conditions across worker restarts; overkill when Redis is already required |
| Celery message headers only | Rejected as sole mechanism | Redelivery count resets on new enqueue from API; not durable across manual re-upload |

### Existing code & infrastructure

- [x] `chunking_service.py` — `partition_pdf`, strategy selection (`hi_res` when `INGESTION_ENABLE_TABLE_EXTRACTION`)  
- [x] `ingestion_tasks.py` — `@shared_task(acks_late=True, reject_on_worker_lost=True)`  
- [x] `ingestion_service.py` — `ingest_pdf` → single `partition_document` call today  
- [x] Celery queues: `ingestion_heavy`, `ingestion_light`, `maintenance`  
- [x] Env flags: `INGESTION_ENABLE_TABLE_EXTRACTION`, `INGESTION_ENABLE_OCR`, `INGESTION_MAX_PAGES_PER_BATCH`, `INGESTION_RETRY_MAX_ATTEMPTS`, `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`  
- [x] `docker-compose.yml` — **no `mem_limit` today** on workers; optional ops mitigation  
- [x] Qdrant upsert + embedding pipeline (downstream of parse)  

### New dependencies

| Package | v1 | Phase 2 | Notes |
|---------|----|---------|-------|
| PyMuPDF (`fitz`) | No | **Yes** | Not in `requirements.txt`. Best for cheap page text probe + page count in Phase 2 routing. |
| `pypdf` | **Yes (v1 batching)** | — | Lightweight PDF page-range split before `partition_pdf`; likely add explicit dep (may exist transitively via `unstructured`). Prefer over PyMuPDF for v1 to minimize new surface. |
| `pdfplumber` | No | Optional | Table heuristic in Phase 2; heavier than fitz for text-empty detection. |

**Current stack:** `unstructured[pdf]==0.22.6`, `pdfminer.six`, `pdf2image`, `Pillow` — no fitz/pdfplumber.

### Final answer

Depends on existing ingestion pipeline (Celery tasks, chunking service, `documents` + `ingestion_jobs` in PostgreSQL, Qdrant write path). Retry guard uses **Redis only** — no schema migration.

### Notes / overrides

**Signed off.**

---

## 5. Definition of Done

**Question:** Định nghĩa "Done" (hoàn thành) cụ thể của tính năng này là gì?

### Layer B — Retry loop fix (required)

- [x] Worker-lost / OOM requeues capped at **N = 3** (`INGESTION_RETRY_MAX_ATTEMPTS`, env-overridable)  
- [x] After cap: `documents.status` → `failed`, `ingestion_jobs.status` → `failed`, persisted `error_message` / `last_error`  
- [x] No infinite requeue for the same `document_id`  
- [x] Unit/integration test: simulated worker-lost / delivery cap → `failed` after N, not forever  
- [x] Existing `except` path still works for catchable exceptions  

**Implementation sketch:** increment Redis counter in `process_document_ingestion` before extract stage; if `count > INGESTION_RETRY_MAX_ATTEMPTS`, short-circuit to `failed`. Add `reconcile_stale_ingestion_jobs` maintenance task for timeout-based cleanup.

### Layer A / Lever 2 — OOM prevention (required)

- [x] `partition_pdf` (wrapper in `chunking_service` or `ingestion_service`) processes PDFs in page batches using `INGESTION_MAX_PAGES_PER_BATCH`  
- [x] Peak RAM bounded for multi-hundred-page PDFs within default Docker memory budget  
- [x] Test or manual proof: previously OOM-ing sample PDF completes or fails gracefully  

**Implementation sketch:** page count via `pypdf` → loop `[start, start+batch)` → `partition_pdf(..., starting_page_number=start+1, ...)` per unstructured API → merge elements with correct `page_number` metadata → existing chunk/embed path unchanged.

### Lever 1 — Smart page routing (optional / phase 2)

- [ ] Deferred — separate change after v1 ships  
- [ ] PyMuPDF per-page scan; `partition_pdf` per page group  
- [ ] Documented heuristic tradeoffs (false positive preferred over false negative)  

**Signed off:** acceptable for Phase 2; not blocking v1 Done.

### Ops & docs

- [x] Env / compose documented: `INGESTION_MAX_PAGES_PER_BATCH`, `INGESTION_RETRY_MAX_ATTEMPTS`, optional worker `mem_limit` example  
- [x] `review.md` scenarios reflected in change artifacts  
- [x] Beads epic created after user says **Go!** (`/openspec-to-beads fix-ingestion-oom-worker-lost-retry`)  

### Out of scope (unless signed off)

- [x] Raising Docker `mem_limit` as the **only** fix — **out of scope**  
- [x] Disabling OCR/table extraction globally as the **only** fix — **out of scope** (env toggles remain **ops mitigation**, documented in v1)  
- [x] Re-ingesting entire corpus after deploy — **out of scope**  

### Final answer

Done when (1) batching bounds RAM for large PDFs, (2) worker-lost retries are capped and terminal `failed` is reachable without catching SIGKILL, and (3) tests prove no infinite loop. Smart routing is Phase 2.

### v1 scope (resolves NEEDS SIGN-OFF)

**v1 = batching + retry cap + stale watchdog + docs.**  
**Phase 2 = per-page cheap classification + PyMuPDF.**

---

## Implementation scope checklist (from `review.md`)

| Item | v1 | Phase 2 | Decision |
|------|----|---------|----------|
| Page batching (`INGESTION_MAX_PAGES_PER_BATCH`) | [x] | | Implement unused config |
| Worker-lost retry cap + `failed` terminal state | [x] | | Redis + reuse `INGESTION_RETRY_MAX_ATTEMPTS` |
| Per-page cheap classification + routing | | [x] | New change after v1 |
| Env toggles (`INGESTION_ENABLE_OCR`, etc.) as ops mitigation | [x] | | Document in design, no code change required |
| Docker `mem_limit` tuning | [x] | | Example in design/compose comments only |

---

## OpenSpec + Beads workflow — next steps

Per `AGENTS.md` and `openspec/AGENTS.md`:

1. **Artifacts** (change folder exists: `openspec/changes/fix-ingestion-oom-worker-lost-retry/`)  
   Generate in order: `proposal.md` → `specs/ingestion-resilience/spec.md` → `design.md` → `adr/NNNN-ingestion-oom-retry.md` → `tasks.md`  
   Use this `answer.md` as the signed requirements input.

2. **User review** — edit artifacts until contract is correct.

3. **User says `Go!`** → run `/openspec-to-beads fix-ingestion-oom-worker-lost-retry` to create Beads epic + tasks with dependencies.

4. **Implement** via `bd ready` loop (`/opsx:apply`):
   - Task A: Wire page batching in `ingestion_service` / `chunking_service`
   - Task B: Redis worker-lost counter + pre-flight fail in `ingestion_tasks`
   - Task C: Stale ingestion watchdog on `maintenance` queue
   - Task D: Tests (`test_ingestion_pipeline.py` + worker-lost simulation)
   - Task E: Ops docs (env, optional `mem_limit`)

5. **Close** → `/opsx:verify` → `/opsx:archive` → `bd dolt push` + git push per Landing the Plane.

---

## Summary of key choices

| Topic | Choice | One-line why |
|-------|--------|--------------|
| Root problem | Infinite worker-lost requeue + unbounded RAM parse | SIGKILL is uncatchable; config knobs exist but are unwired |
| v1 scope | Batching + retry cap | Fixes correctness first; routing is optimization |
| Batch size | 5 (existing default) | Already in config; bounds hi_res peak RAM |
| Retry cap N | 3 (existing `INGESTION_RETRY_MAX_ATTEMPTS`) | Reuse existing setting |
| Counter store | Redis | No DB migration; infra already present |
| PDF split lib (v1) | `pypdf` | Minimal dep for page ranges; defer PyMuPDF to Phase 2 |
| Smart routing | Phase 2 | Heuristic + dependency cost; batching is sufficient for OOM ceiling |
| Concurrent jobs | Existing concurrency controls | `concurrency=1` on heavy worker + local semaphore |
| Partial failure | All-or-nothing ingest | Match current Qdrant upsert timing; cleanup on fail |

---

*This document supersedes draft answers in `ingestion-oop-retry-checklist.md`. After approval, copy resolved checkboxes into OpenSpec `proposal.md` and proceed to artifact generation.*
