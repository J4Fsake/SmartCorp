# SmartCope ingestion resilience — code review

Reviews for OpenSpec change `fix-ingestion-oom-worker-lost-retry` and related Beads tasks.

---

## SmartCope-k71 — §5 Stale processing watchdog

**Review type:** Bugbot (`/review-bugbot`)  
**Date:** 2026-07-01  
**Branch:** `fix/ingestion-oom-retry`  
**Beads:** SmartCope-k71 (closed)

### Summary

**Bugbot found 1 finding** (high severity). Watchdog wiring (task, Beat schedule, docker-compose `beat`) matches tasks §5.1–5.4, but the heartbeat gap creates a real false-positive risk for long embed phases.

### Findings

| Severity | Location | Finding |
|----------|----------|---------|
| High | `server/app/tasks/ingestion_tasks.py:314-336` | **Embed phase lacks job heartbeat.** `process_document_ingestion` refreshes `ingestion_jobs.updated_at` only via `on_parse_batch_complete` inside `ingest_pdf`. Stage commits for chunk/embed/index run **before** `ingest_pdf` starts, so the long post-parse work (summarise, split, annotate, embed loop, deferred Qdrant upsert) can run 30+ minutes with no heartbeat. The stale watchdog treats that as dead and fails healthy in-flight jobs once `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS` (default 1800s) elapses since the last parse batch. |

### Verification

The heartbeat path:

```python
def _touch_job_heartbeat(db, job: IngestionJob) -> None:
    job.updated_at = _utcnow()
    db.add(job)
    db.commit()
```

It is wired only to parse-batch completion in `process_document_ingestion` via `on_parse_batch_complete=lambda: _touch_job_heartbeat(db, job)`.

Inside `ingest_pdf`, Phase B (chunk → summarise → split → annotate → embed → upsert) has **no** heartbeat callback. The embed loop in `server/app/services/ingestion_service.py` runs without touching `job.updated_at`.

The watchdog predicate matches design §5.2 (`processing` + `running` + stale `updated_at`):

- `Document.status == processing`
- `IngestionJob.status == running`
- `IngestionJob.updated_at < now - INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`

A large document that finishes parsing quickly but spends >30 minutes embedding can be incorrectly marked `failed` with `stale_processing_timeout`.

### k71 acceptance checklist (§5.1–5.4)

| Task | Status | Notes |
|------|--------|-------|
| 5.1 `reconcile_stale_ingestion_jobs` on `maintenance` | Done | Task + `_fail_stale_ingestion_job` with cleanup |
| 5.2 Stale predicate | Done | Matches spec |
| 5.3 Celery Beat every 5 min | Done | `celery_app.py` `schedule: 300.0` |
| 5.4 docker-compose `beat` + README | Done | `beat` service present; README documents requirement |

### Additional gaps (not Bugbot findings)

1. **No watchdog tests yet** — `tasks.md` §6.5 (positive) and §6.6 (negative) are still unchecked; no `reconcile_stale` / `watchdog` tests in `server/app/tests/`.
2. **Stage labels are misleading** — `current_stage` is set to `chunk`/`embed`/`index` before `ingest_pdf` runs, so ops dashboards can show the wrong stage during actual parse/embed work. Does not break the watchdog by itself, but hurts debugging.
3. **§3.5 heartbeat intent** — Design calls for heartbeat on each stage transition **and** each parse batch. Stage transitions refresh `updated_at`, but post-parse embed work is uncovered (see high finding above).

### Recommended fix

Extend heartbeat into Phase B of `ingest_pdf`, e.g.:

- Add `on_embed_batch_complete` (or a generic `on_heartbeat`) in `ingest_pdf` and call `_touch_job_heartbeat` from the embed loop, **or**
- Pass a heartbeat callback into `_measure_stage` for long-running steps (summarise, annotate).

Then add §6.5/6.6 tests with a fake clock or patched `updated_at`.

### Bottom line

k71 wiring is in place and matches the spec, but the heartbeat gap should be fixed before treating §5 as production-safe.

---

## SmartCope-k71 — Security review

**Review type:** Security Review (`/review-security`)  
**Date:** 2026-07-01  
**Branch:** `fix/ingestion-oom-retry`  
**Beads:** SmartCope-k71 (closed)

### Summary

**Security review found no issues** (no medium, high, or critical findings with realistic exploitability).

Celery maintenance tasks and Beat add no new HTTP attack surface. Authorization on upload/delete remains manager-gated. Qdrant cleanup is scoped by DB `document_id`. The worker-lost Redis counter does not introduce a cross-user bypass beyond existing broker/Redis trust assumptions. The branch **hardens** retrieval (paginated Qdrant delete, delete-at-start `ready` guard, fail-closed redelivery cap).

The embed-phase heartbeat gap (Bugbot high finding above) is an **operational availability** risk for long ingests, not a cross-tenant or authorization bypass — below the security reporting threshold.

### Findings

| Severity | Location | Finding |
|----------|----------|---------|
| — | — | No medium+ security issues identified |

### Scope reviewed

| Area | Changed files / behavior |
|------|---------------------------|
| Stale watchdog | `reconcile_stale_ingestion_jobs`, `_find_stale_processing_jobs`, `_fail_stale_ingestion_job`, Beat schedule in `celery_app.py` |
| Heartbeat | `_touch_job_heartbeat`, `_set_job_status` → `updated_at`, parse-batch callback |
| Qdrant cleanup | `delete_document_qdrant_payload`, `_cleanup_partial_writes`, delete-at-start guard |
| Worker-lost cap | `ingestion_worker_lost_counter.py`, preflight in `process_document_ingestion` |
| API touchpoint | `items.py` delegates delete to shared helper (same auth as before) |

### Trust boundaries checked

#### 1. Watchdog — no new external attack surface

`reconcile_stale_ingestion_jobs` is Celery-only on the `maintenance` queue, scheduled by Beat every 300s. It accepts no caller-supplied IDs; it queries DB rows matching `processing` + job `running` + stale `updated_at`, then fails those rows and runs `_cleanup_partial_writes`.

- **Attack path:** None for unauthenticated or normal authenticated users. Triggering it requires Celery broker access (pre-existing infrastructure trust boundary).
- **Cross-user impact:** Actions are keyed off DB `document_id` from the join. No path for user A to target user B’s document except by already having DB/Celery compromise.
- **Stale-job selection:** Query can match any `running` job for a document (not explicitly “latest job only”). In practice one job is created per upload, and supersede/delete paths mark old jobs `failed`. No realistic attacker-controlled path to force false reconciliation on another user’s document was found.

#### 2. Embed-phase heartbeat gap — operational, not security

Long embed phases (> `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`, default 1800s) can be marked `failed` by the watchdog and have Qdrant payload removed via `_fail_stale_ingestion_job` → `_cleanup_partial_writes`.

Why not reported as medium+ security:

- Affects the **same document’s ingestion pipeline** (availability/integrity of that upload), not cross-user retrieval or RBAC.
- Exploit requires a manager to upload a document that legitimately runs long embed work — not low-cost amplification against other tenants/users.
- Does not bypass `role_allowed`, citation permission checks, or expose data to unauthorized roles.

#### 3. Qdrant deletion — scoped correctly; net hardening

- `_cleanup_partial_writes` now calls paginated `delete_document_qdrant_payload` instead of `role_allowed=[]` (which left searchable vectors).
- Delete-at-start runs only when `document.status ∈ {pending, processing, failed}` — **skips `ready`**, preventing accidental wipe of a live index on mistaken re-enqueue.
- HTTP delete still requires `require_role_manager` on `DELETE /documents/{id}`. Task paths use `document_id` from DB with a fixed Qdrant filter on `document_id`.

**Note (out of scope):** Unauthenticated `/api/qdrant/*` routes pre-exist in `main.py`. This diff does not widen that surface.

#### 4. Worker-lost Redis counter — infra trust boundary unchanged

- Keys: `smartcope:ingestion:worker_lost:{document_id}` via `CELERY_BROKER_URL`.
- `INCR` only on Celery `redelivered`; fresh enqueue blocked while counter > max.
- Manipulating another document’s counter requires **Redis/broker write access**, not an application API. Upload/enqueue remains `require_role_manager`.

#### 5. Authorization / data exposure on changed paths

| Path | Auth | Notes |
|------|------|-------|
| Document upload / confirm | `require_role_manager` | Unchanged |
| Document delete + Qdrant wipe | `require_role_manager` | Unchanged; now paginated delete |
| `process_document_ingestion` | Celery internal | `role_allowed` still from `document.permissions` in DB |
| `get_ingestion_job` | `get_current_user` + role intersection | Unchanged |
| Watchdog logs / task return | Internal | Logs `document_id` / `job_id` UUIDs only — no credentials or file contents |

Preflight cap path correctly avoids download/parse when over cap (`test_delivery_cap_redelivery_fails_before_download`).

### Security improvements in this diff (not findings)

1. **Retrieval leak reduction:** Failed/stale jobs now delete Qdrant points (paginated), fixing orphan-vector risk from the old `role_allowed=[]` cleanup.
2. **`ready` guard:** Prevents destructive re-ingest from wiping a production index.
3. **Fail-closed redelivery cap:** Limits unbounded worker-lost retry amplification when Redis is available.

### Explicitly not raised (per triage rules)

- Unauthenticated Qdrant admin API — unchanged code, not made newly exploitable by this diff.
- PDF/`pypdf` resource usage — bounded by manager-only upload + existing size/page limits; shared-worker DoS is authenticated manager scope, not cross-user.
- Redis without auth in local `docker-compose` — deployment hardening, pre-existing.
- Prompt/LLM/agent trust boundaries — not touched.

### Assumptions

- Upload enqueue paths use `require_role_manager`
- Production Redis is not publicly reachable and uses authentication (infra hardening)

### Recommended follow-ups (operational, not security blockers)

1. **Embed-phase heartbeat** — extend `_touch_job_heartbeat` into embed/long Phase B steps (see Bugbot section above).
2. **Infra:** Ensure production Redis is not publicly reachable and uses authentication.
3. **Tests:** `tasks.md` §6.5/6.6 watchdog tests still open — quality gate, not a security finding.

### Bottom line

k71 watchdog wiring (maintenance queue, Beat schedule, stale predicate, `_fail_stale_ingestion_job` cleanup) does not introduce validated medium+ security vulnerabilities. Related resilience changes **improve** index cleanup and ingestion failure semantics without weakening RBAC or cross-user isolation.

---

## Prior reviews (same change)

### Security review (branch-wide, pre-k71 focus)

**Date:** 2026-06-30  
**Result:** No medium+ issues on branch changes.

Superseded for k71-specific analysis by the SmartCope-k71 security section above (2026-07-01).

### Earlier ingestion OOM / worker-lost review notes

Manual checklist items from pre-k71 review:

- [ ] Read `process_document_ingestion` and confirm preflight runs before `delete_document_qdrant_payload`, `_set_document_status(..., processing)`, and `cloudflare.download_file_as_stream`.
- [ ] Confirm `bind=True` on `@shared_task` and `self` as first parameter.
- [ ] Grep for tests mocking `delivery_info` or `redelivered` on `process_document_ingestion` — expect **none** today.
- [ ] Run `pytest server/app/tests/test_ingestion_worker_lost_counter.py -q` — expect pass.
- [ ] Check `INGESTION_RETRY_MAX_ATTEMPTS` default in `server/app/core/config.py` (expected: 3).
- [ ] Read `openspec/changes/fix-ingestion-oom-worker-lost-retry/design.md` D2 for re-enqueue / counter-delete semantics after cap.
- [x] Run `/review-security` on branch changes — completed 2026-06-30; no medium+ issues.
- [x] Run `/review-security` on SmartCope-k71 — completed 2026-07-01; no medium+ issues.
- [ ] Confirm upload enqueue paths use `require_role_manager` (security review assumption).
- [ ] Confirm production Redis is not publicly reachable and uses authentication (infra hardening).

### Recommended next steps

1. Fix embed-phase heartbeat (k71 high finding).
2. Implement §6 tests (6.5, 6.6 watchdog; 6.1b+ remaining AC).
3. Document ops policy: after cap `failed`, should counter be cleared before manual re-enqueue?
4. Proceed with remaining epic tasks (SmartCope-02x §6 Tests).

### Test status at prior review time

```
pytest app/tests/test_ingestion_worker_lost_counter.py app/tests/test_ingestion_pipeline.py -q
→ 28 passed (venv: server/smartcope)
```

Task-layer cap tests (§6.1+) were **not** all present at that review time.
