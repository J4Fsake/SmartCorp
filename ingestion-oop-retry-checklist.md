# Ingestion OOM & Worker-Lost Retry — Requirements Checklist

**Change:** `fix-ingestion-oom-worker-lost-retry`  
**Source:** PO / Lead Engineer interview (5 questions) + `review.md`  
**Status:** Draft — confirm items marked `[ ] NEEDS SIGN-OFF`

---

## Interview sign-off

| # | Question | Answered | Signed off |
|---|----------|----------|------------|
| 1 | Problem & pain | [x] | [ ] |
| 2 | Happy path | [x] | [ ] |
| 3 | Critical edge case | [x] | [ ] |
| 4 | Dependencies | [x] | [ ] |
| 5 | Definition of Done | [x] | [ ] |

---

## 1. Problem & pain — What does this solve for users?

**Question:** Tính năng này giải quyết vấn đề hay nỗi đau gì cho người dùng?

### Who is affected

- [ ] **Admin / uploader** — uploads a document and sees the job stuck in `running` indefinitely
- [ ] **End user (Q&A)** — cannot get answers from documents that never finish ingesting
- [ ] **Dev / Ops** — must kill workers, clear queues, or restart Docker manually; machine slows or freezes from repeated OOM

### What they see

- [ ] Celery worker logs: `ForkPoolWorker-N` dies with signal 9 (SIGKILL) during PDF parse (`hi_res` + layout/OCR)
- [ ] Same document re-queued endlessly (`reject_on_worker_lost=True` + `acks_late=True`)
- [ ] UI: document / ingestion job never reaches `FAILED` or `COMPLETED`
- [ ] Host RAM pressure worsens each retry cycle

### Root cause (technical)

- [ ] OOM from rasterizing all pages at once (`partition_pdf` single strategy per file) — peak RAM ∝ page count × resolution, not file size
- [ ] SIGKILL is not catchable in Python → `except` in `ingestion_tasks.py` never runs → no `FAILED` transition
- [ ] Worker-lost requeue has **no retry cap** → infinite loop for deterministically OOM-ing files

### Severity

- [ ] **High** — one bad PDF can block or degrade the entire ingestion pipeline and host
- [ ] Not limited to “large files”; a small (e.g. 1.3 MB) multi-page PDF can trigger OOM under 4 GB Docker limit

**Draft answer (from `review.md`):**  
Admins and the system suffer when ingestion jobs never complete: workers OOM on `hi_res`/OCR paths, Celery requeues forever, documents stay `running`, and repeated OOM cycles degrade the whole machine. End users lose access to knowledge from those documents.

**Notes / overrides:**  
_[ ] NEEDS SIGN-OFF_

---

## 2. Happy path — User action & system response

**Question:** Happy path cụ thể: Người dùng thực hiện thao tác gì và hệ thống phản hồi gì?

### User flow

- [ ] Admin uploads a PDF (any mix of text, tables, or scanned pages) via the existing upload UI / API
- [ ] System enqueues ingestion on Celery (`ingestion_heavy` or equivalent queue)
- [ ] Admin sees job progress → terminal state (`COMPLETED` or explicit `FAILED` with reason)

### System behavior (target)

- [ ] **Page batching:** PDF processed in batches (e.g. `INGESTION_MAX_PAGES_PER_BATCH=5`) so peak RAM is bounded per batch, not whole file
- [ ] **Optional routing (phase 2):** cheap per-page classification (PyMuPDF/pdfplumber) routes most pages to `fast`, only scan/table pages to `hi_res`/OCR
- [ ] Ingestion completes: chunks embedded, Qdrant + PostgreSQL updated, document status `COMPLETED`
- [ ] UI reflects success within normal SLA (no manual worker restart)

### On recoverable failure

- [ ] Transient errors use existing retry logic with bounded attempts
- [ ] After max worker-lost / OOM retries, document marked **`FAILED`** with actionable error (e.g. “ingestion failed after N worker crashes — document may exceed memory limits”)
- [ ] Queue drains; other documents continue ingesting

**Draft answer:**  
Admin uploads a document → worker ingests in page batches with bounded RAM → job completes and appears searchable in Q&A. If the file cannot be processed safely, the job fails clearly once (after capped retries), not silently forever.

**Notes / overrides:**  
_[ ] NEEDS SIGN-OFF — confirm batch size default (5) and whether smart page routing is in scope for v1 or phase 2_

---

## 3. Critical edge case

**Question:** Edge case (trường hợp biên) nào quan trọng nhất cần phải xử lý?

### Priority edge cases

- [ ] **Worker-lost infinite retry loop** (highest priority)  
  Same file OOMs identically every attempt; without a cap, system never progresses and never marks `FAILED`

- [ ] **SIGKILL / OOM uncatchable**  
  Failure must be detected **outside** the task `try/except` (delivery count, worker-lost counter, heartbeat, or broker metadata)

- [ ] **All pages need `hi_res`** (e.g. every page has tables)  
  Batching alone must still cap RAM; routing-only fix is insufficient

- [ ] **Scanned PDF (no text layer)**  
  Must still get OCR path for those pages without OOM-ing the whole file at once

- [ ] **Concurrent ingestion**  
  Multiple large jobs should not combine to OOM despite per-job batching — [ ] NEEDS SIGN-OFF on concurrency limits

- [ ] **Partial batch failure**  
  One batch fails mid-file → document should not leave orphan chunks or ambiguous `running` state

**Draft answer:**  
The most critical edge case is **deterministic OOM + unbounded worker-lost requeue**: the same document kills the worker repeatedly, never hits Python exception handling, and blocks operational trust. Second: **every-page-`hi_res` PDFs** still OOM if batching is not enforced.

**Notes / overrides:**  
_[ ] NEEDS SIGN-OFF_

---

## 4. Dependencies — Existing DB tables & functionality

**Question:** Tính năng này có phụ thuộc (depend on) vào bảng database hoặc chức năng nào sẵn có không?

### Database (verify against `docs/database_overall_v2.md` before implementation)

- [ ] `documents` — status transitions (`running` → `COMPLETED` / `FAILED`), error message field
- [ ] `document_versions` / versioning tables — if ingestion is version-scoped
- [ ] `chunks` / chunk metadata — written after successful parse
- [ ] Ingestion job / task tracking tables — if separate from `documents`
- [ ] **No new tables required** for retry counter — [ ] NEEDS SIGN-OFF (Redis vs DB vs Celery headers)

### Existing code & infrastructure

- [ ] `server/app/services/chunking_service.py` — `partition_pdf`, strategy selection
- [ ] `server/app/tasks/ingestion_tasks.py` — `@shared_task(acks_late=True, reject_on_worker_lost=True)`
- [ ] `server/app/services/ingestion_service.py` — `ingest_pdf` → `partition_document`
- [ ] Celery queues: `ingestion_heavy`, `ingestion_light`
- [ ] Env flags: `INGESTION_ENABLE_TABLE_EXTRACTION`, `INGESTION_ENABLE_OCR`, `INGESTION_MAX_PAGES_PER_BATCH`
- [ ] `docker-compose.yml` — worker `mem_limit` (optional mitigation)
- [ ] Qdrant upsert + embedding pipeline (downstream of parse)

### New dependencies (if smart routing in scope)

- [ ] PyMuPDF (`fitz`) and/or `pdfplumber` — [ ] NEEDS SIGN-OFF — check `requirements.txt`

**Draft answer:**  
Depends on existing ingestion pipeline (Celery tasks, chunking service, document status in PostgreSQL, Qdrant write path). Retry guard likely needs Redis or task metadata — confirm no schema change vs. minimal migration.

**Notes / overrides:**  
_[ ] NEEDS SIGN-OFF_

---

## 5. Definition of Done

**Question:** Định nghĩa "Done" (hoàn thành) cụ thể của tính năng này là gì?

### Layer B — Retry loop fix (required)

- [ ] Worker-lost / OOM requeues are **capped** at N attempts (N configurable, default TBD)
- [ ] After cap: document status → **`FAILED`** with persisted error reason
- [ ] No infinite requeue for the same `document_id` / task payload
- [ ] Unit/integration test: simulated worker-lost → fails after N, not forever
- [ ] Existing `except` path still works for catchable exceptions

### Layer A / Lever 2 — OOM prevention (required)

- [ ] `partition_pdf` (or wrapper) processes PDFs in **page batches** using `INGESTION_MAX_PAGES_PER_BATCH`
- [ ] Peak RAM stays bounded for multi-hundred-page PDFs in default Docker memory budget
- [ ] Test or manual proof: previously OOM-ing sample PDF completes or fails gracefully

### Lever 1 — Smart page routing (optional / phase 2)

- [ ] Cheap per-page scan: text-empty → OCR; table heuristic → `hi_res`; else `fast`
- [ ] `partition_pdf` called per page group with correct `starting_page_number`
- [ ] Documented tradeoff: heuristic false negatives/positives acceptable — [ ] NEEDS SIGN-OFF

### Ops & docs

- [ ] Env / compose documented for memory-sensitive deployments
- [ ] `review.md` scenarios covered in change artifacts (`proposal`, `design`, `tasks`)
- [ ] Beads epic created after user says **Go!**

### Out of scope (unless signed off)

- [ ] Raising Docker `mem_limit` as the **only** fix
- [ ] Disabling OCR/table extraction globally as the **only** fix
- [ ] Re-ingesting entire corpus after deploy

**Draft answer:**  
Done when (1) batching bounds RAM for large PDFs, (2) worker-lost retries are capped and terminal `FAILED` is reachable without SIGKILL being catchable, and (3) tests prove no infinite loop. Smart routing is a bonus if in v1 scope.

**Notes / overrides:**  
_[ ] NEEDS SIGN-OFF — confirm v1 scope: batching + retry cap only vs. include page routing_

---

## Implementation scope checklist (from `review.md`)

Use when writing `proposal.md` / `design.md`:

| Item | v1 | Phase 2 | Done |
|------|----|---------|------|
| Page batching (`INGESTION_MAX_PAGES_PER_BATCH`) | [ ] | | [ ] |
| Worker-lost retry cap + `FAILED` terminal state | [ ] | | [ ] |
| Per-page cheap classification + routing | | [ ] | [ ] |
| Env toggles (`INGESTION_ENABLE_OCR`, etc.) as ops mitigation | [ ] | | [ ] |
| Docker `mem_limit` tuning | [ ] | | [ ] |

---

## Next steps

1. [ ] User signs off all five sections (replace `NEEDS SIGN-OFF`)
2. [ ] Run OpenSpec artifact generation (`proposal` → `specs` → `design` → `adr` → `tasks`)
3. [ ] User says **Go!** → `/openspec-to-beads fix-ingestion-oom-worker-lost-retry`
4. [ ] Implement via `/opsx:apply`
