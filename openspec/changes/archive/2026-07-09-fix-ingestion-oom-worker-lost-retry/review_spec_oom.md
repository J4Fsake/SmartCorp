# Review kiến trúc: `fix-ingestion-oom-worker-lost-retry`

**Reviewer role:** Systems/AI Architect (khắt khe)  
**Phạm vi:** `proposal.md`, `design.md`, `tasks.md`, ADR-0008, đối chiếu code hiện tại

**Lịch sử review:**

| Vòng | Ngày | Trạng thái artifact |
|------|------|---------------------|
| **v1** | 2026-06-29 | `proposal` / `design` / `tasks` bản đầu — nhiều lỗ hổng |
| **v2 (delta)** | 2026-06-29 | `proposal` / `design` / `tasks` đã cập nhật — **`proposal.md` là hợp đồng hành vi** (`spec.md` lỗi thời, không dùng) |
| **v3 (sync)** | 2026-06-29 | Artifact đồng bộ — `spec.md` + ADR-0009 + checklist §F hoàn tất — xem Phần III |

**Tiêu chí đánh giá:** Logic & Edge Cases · Tích hợp ingestion↔retrieval · Hiệu năng · Acceptance Criteria

---

# Phần I — Review v1 (trước cập nhật artifact)

> Các mục dưới đây phản ánh artifact **ban đầu**. Phần II ghi nhận mục nào đã được xử lý trong `proposal` / `design` / `tasks` mới.

## 0. Lỗ hổng quy trình (v1)

| Vấn đề | Chi tiết |
|--------|----------|
| **Thiếu `spec.md`** | ADR-0008 trỏ tới `specs/ingestion-resilience/spec.md` nhưng thư mục change không có file spec. |
| **ADR accepted trước spec** | ADR-0008 status `accepted` trong khi requirement chưa có Scenario Given/When/Then. |
| **Mâu thuẫn status vocabulary** | Checklist ngoài change dùng `COMPLETED`/`running`; code dùng `ready`/`processing`/`failed`. |

**Đề xuất v1:** Tạo `spec.md` với Scenario cụ thể.  
**Cập nhật v2:** Dùng `proposal.md` + `tasks.md` §6 làm contract; xem Phần II §A–B.

---

## 1. Logic & Edge Cases (v1)

### 1.1 Counter Redis tăng trên *mọi* lần chạy task

Design D2 (cũ): `INCR` tại đầu mỗi `process_document_ingestion` → gộp worker-lost và catchable failure.

**Đề xuất v1:** Chỉ `INCR` khi `redelivered`, hoặc reset counter khi catchable `except`.  
**→ v2: ĐÃ XỬ LÝ** (design D2 mới, tasks §4).

### 1.2 Off-by-one `INGESTION_RETRY_MAX_ATTEMPTS`

**Đề xuất v1:** Ghi rõ N heavy-work deliveries, lần N+1 fail-fast.  
**→ v2: ĐÃ XỬ LÝ** (design D2); còn cần bảng ví dụ trong proposal — xem Phần II §C.1.

### 1.3 Redis down — hành vi chưa chốt

**Đề xuất v1:** Fail closed.  
**→ v2: ĐÃ XỬ LÝ** (design D2, tasks 4.5, 6.7).

### 1.4 Short-circuit vs cập nhật status

**Đề xuất v1:** INCR/check trước khi set `processing`.  
**→ v2: ĐÃ XỬ LÝ** (design D2 mandatory order).

### 1.5 OOM ngoài parse stage

**Đề xuất v1:** Ghi scope parse-only; known gap embed/`read()`.  
**→ v2: ĐÃ XỬ LÝ** (proposal v1 scope limits, design D1 gap, tasks 2.6).

### 1.6 Batch 5 trang `hi_res` vẫn OOM

**Đề xuất v1:** Terminal failure, không guarantee success.  
**→ v2: ĐÃ XỬ LÝ** (proposal, design Non-Goals).

### 1.7 `starting_page_number` không đủ giới hạn RAM

**Đề xuất v1:** Physical `pypdf` slice per batch.  
**→ v2: ĐÃ XỬ LÝ** (design D1, proposal line 11).

### 1.8 Chunk boundary giữa batch

**Đề xuất v1:** Overlap/dedup hoặc test section span.  
**→ v2: MỘT PHẦN** — design D4 chấp nhận trade-off + test page 1..N; chưa test heading cross-boundary — xem Phần II §C.4.

### 1.9 `_cleanup_partial_writes` không xóa points

**Đề xuất v1:** `_delete_document_qdrant_payload`; defer upsert.  
**→ v2: ĐÃ XỬ LÝ** (design D4, tasks §3).

### 1.10 Worker-lost — ai mark `failed`, ack behavior

**Đề xuất v1:** Short-circuit `return` sau terminal `failed`.  
**→ v2: ĐÃ XỬ LÝ** (design D2, tasks 4.3).

### 1.11 Stale watchdog false positive & thiếu Beat

**Đề xuất v1:** Heartbeat `updated_at`; Celery Beat.  
**→ v2: ĐÃ XỬ LÝ trong design/tasks**; compose chưa có worker-beat — xem Phần II §C.8.

### 1.12 `INGESTION_RETRY_*_SECONDS` reuse sai

**Đề xuất v1:** Đổi tên config; bỏ claim autoretry.  
**→ v2: ĐÃ LÀM RÕ** (design D2 note; rename deferred Phase ops).

---

## 2. Rủi ro tích hợp (v1)

| Rủi ro | Đề xuất v1 | Trạng thái v2 |
|--------|------------|---------------|
| `page_number` / `block_id` sai sau merge | Fixture ≥10 trang | **Giảm** — physical slice + offset; còn batch-edge quality |
| Partial Qdrant + PG lệch phase | Defer upsert + delete on fail | **Giảm mạnh** — D4; còn scroll limit 1000 |
| `role_allowed=[]` ≠ delete | `_delete_document_qdrant_payload` | **Đã ghi trong tasks §3** |
| `failed` doc còn trong index | Qdrant count = 0 assert | **tasks 6.3** |
| Re-upload vs counter Redis | OK với `document_id` mới | **OK** |
| Modified capabilities | Cross-ref UI | Proposal vẫn “none” — chấp nhận nếu `ingestion-resilience` cover |

---

## 3. Điểm nghẽn hiệu năng (v1)

| Bottleneck | Đề xuất v1 | Trạng thái v2 |
|------------|------------|---------------|
| Head-of-line blocking | Document stall bound | **Đã ghi** (design Risks, tasks 7.4); DLQ vẫn optional |
| Wall-clock tăng theo số trang | Ghi throughput regression | **Đã ghi** trong design Risks |
| `max-tasks-per-child=5` | Tune | **Chưa có task đo** — ops risk |
| `INGESTION_MAX_LOCAL_CONCURRENCY=2` | Sequential batch loop | **tasks 2.5** |
| Horizontal scale | Distributed limit / RAM math | **design D5, tasks 7.4** |
| Watchdog scan | `INGESTION_WATCHDOG_SCAN_BATCH_SIZE` | **tasks §5** |

---

## 4. Acceptance Criteria (v1)

**v1:** `tasks.md` thiếu AC testable; cần bổ sung vào `spec.md`.

**v2:** `tasks.md` §6 (6.1–6.8) **đủ làm khung test** — xem Phần II §E. Không cần `spec.md` nếu coi `tasks.md` §6 là AC mirror.

---

## Tóm tắt ưu tiên v1 (đã lỗi thời)

1. ~~Viết `spec.md`~~ → dùng `proposal.md` + `tasks.md` §6  
2. ~~Sửa D1 physical slice~~ → **done**  
3. ~~Sửa D2/D4 counter + cleanup~~ → **done**  
4. ~~Scope OOM parse-only~~ → **done**  
5. ~~Redis fail-closed + ack~~ → **done**  
6. ~~Watchdog heartbeat + Beat~~ → **done in design**; compose pending  
7. ~~AC testable~~ → **done in tasks §6**

---

# Phần II — Review v2 (delta, sau cập nhật artifact)

**Giả định:** `spec.md` lỗi thời; **`proposal.md` + `design.md` + `tasks.md`** là hợp đồng hành vi.

> **v3 (2026-06-29):** Artifact đã đồng bộ lại — xem Phần III. `spec.md` **được dùng** cùng `proposal` + `tasks.md` §6. ADR-0009 supersede 0008. Compose đã có `beat`.

## Verdict tổng quan

| Tiêu chí | Trước cập nhật (v1) | Sau cập nhật (v2) |
|----------|---------------------|-------------------|
| Logic & edge cases | Nhiều lỗ hổng | **~80% đóng**; còn `redelivered` reliability, delete pagination, embed-phase RAM |
| Tích hợp | Rủi ro cao cleanup/Qdrant | **Giảm đáng kể**; còn scroll limit + batch-edge quality |
| Hiệu năng | Chưa document | **Đã document**; DLQ vẫn optional |
| AC / testability | Thiếu | **Đủ cho implement** qua `tasks.md` §6 |
| Quy trình | Blocked on `spec.md` | **Unblocked** nếu dùng `proposal` — **blocked on ADR drift** |

**Có thể “Go!” cho Beads** sau khi hoàn thành checklist Phần II §F.

---

## A. Mâu thuẫn nội bộ — vẫn tham chiếu `spec.md`

`proposal.md` dòng 44 vẫn ghi:

> Tests — measurable ACs per `specs/ingestion-resilience/spec.md`

Thư mục change **không có** file đó; AC thực tế nằm ở `tasks.md` §6.

**Đề xuất:** Sửa dòng 44 → `tasks.md` §6 (hoặc “proposal + design D2/D4”). Xóa mọi pointer tới `spec.md` trong change folder.

---

## B. ADR-0008 lệch so với proposal/design — nghiêm trọng

ADR ghi *immutable once accepted* (`openspec/config.yaml`) nhưng vẫn mô tả **phiên bản cũ**:

| ADR-0008 (hiện tại) | proposal / design (mới) |
|---------------------|-------------------------|
| “Increment at task start” | `INCR` chỉ khi `redelivered` |
| “partition_pdf with page-range parameters” | physical `pypdf` slice, không `starting_page_number` alone |
| Watchdog: stuck “longer than 1800s” (ngầm `started_at`) | predicate `job.updated_at` heartbeat |
| Cleanup không nêu delete points | `_delete_document_qdrant_payload` |
| “Peak RAM upper bound” | “reduces OOM frequency”; known gaps |

Implementer đọc ADR trước (`AGENTS.md`) có thể code **sai contract**.

**Đề xuất:**

- **ADR-0009** supersede 0008, **hoặc**
- Cập nhật pointer ADR → `proposal.md` là behavioral source (nếu policy cho phép).

Ít nhất sửa soundbite và §3 Decision cho khớp D1–D4 mới.

---

## C. Lỗ hổng logic còn sót

### C.1 Semantics delivery cap — dễ hiểu nhầm khi test

Design D2: delivery đầu **không** increment; lần redeliver thứ 1 → `INCR=1`, …

Với `MAX=3`, cần làm rõ trong **proposal** (không chỉ design):

- Cho phép **1 lần heavy đầu + 3 redeliver** hay **tổng 3 lần heavy**?
- `tasks.md` 6.1: “mock 4 redeliveries → failed on 4th” — chưa nói lần **first delivery** có OOM không.

**Đề xuất:** Thêm bảng ví dụ 4–5 dòng trong `proposal.md`:

| Delivery # | `redelivered` | count sau INCR | Hành vi |
|------------|---------------|----------------|---------|
| 1 | false | — | heavy work |
| 2 | true | 1 | heavy work |
| … | … | … | … |

### C.2 `delivery_info['redelivered']` — giả định chưa validate

Celery/Kombu có thể không set `redelivered` đúng mọi broker config. Counter **không tăng** → vòng lặp OOM quay lại (bug gốc).

**Đề xuất:**

- Task 6.1: integration test với broker Redis thật, không chỉ mock.
- Fallback belt-and-suspenders: `INCR` khi `job.started_at` đã set và job chưa `succeeded` trên delivery không phải lần đầu.

### C.3 D4 Phase B — defer upsert tăng peak RAM embed

Design Risks §106 đã ghi trade-off. `tasks.md` 3.2 collect toàn bộ embed in memory → file lớn (4000 chunks × 768-dim) có thể OOM **ở embed**, không phải parse.

**Đề xuất:** Proposal thêm known gap “defer upsert may increase embed-phase peak RAM”; hoặc hybrid buffer theo `INGESTION_EMBED_BATCH_SIZE` + delete on failure (đã có 3.4 idempotent delete at start).

### C.4 Chunk boundary — trade-off chấp nhận nhưng test yếu

Design D4: accept v1 trade-off + test `page_number` 1..N. **Không** test section span qua batch boundary → citation semantic drift trên PDF thật.

**Đề xuất:** Fixture PDF có heading giữa trang 5–6 (batch boundary) + assert chunk title; hoặc ghi explicit “known quality degradation at batch edges” trong proposal.

### C.5 Task 3.4 — idempotent delete at start

Xóa Qdrant mỗi task start có thể xóa index document đang `ready` nếu re-enqueue nhầm.

**Đề xuất:** Chỉ delete khi `document.status in (pending, processing)` hoặc job mới; ghi trong proposal.

### C.6 Cap short-circuit — document đã `processing` từ vòng OOM trước

3 lần OOM đã set `processing`; lần 4 mark `failed` — OK. Nên assert `error_message` chứa `worker_lost` trong test 6.1.

### C.7 `_delete_document_qdrant_payload` scroll `limit=1000`

`items.py` scroll `limit=1000` — document >1000 points có thể còn orphan sau cleanup → test 6.3 pass sai với fixture nhỏ.

**Đề xuất:** `tasks.md` 3.3: delete phải paginate scroll đến hết; test mock >1000 points.

### C.8 Beat / worker-beat trong compose

`tasks.md` 5.3–5.4 yêu cầu Celery Beat mỗi 5 phút; `docker-compose.yml` chưa có service `beat`. Watchdog **không chạy** nếu ops quên.

**Đề xuất:** Task 5.4 blocking; thêm `worker-beat` vào proposal Impact + compose.

---

## D. Rủi ro tích hợp — còn lại (v2)

| Mục | Đánh giá |
|-----|----------|
| Partial Qdrant + PG | **Giảm mạnh** nhờ D4 + delete — còn rủi ro scroll limit (C.7) |
| `page_number` / `block_id` | **Giảm** nhờ physical slice — còn batch-edge chunks (C.4) |
| Re-ingest / re-upload | Task 3.4 + reclaim flow — cần guard status (C.5) |
| Modified capabilities | Proposal “none” — OK nếu `ingestion-resilience` cover terminal `failed` |

---

## E. Acceptance criteria — đánh giá v2

`tasks.md` §6 **đủ làm khung test tự động** cho hầu hết mục review v1 §4.

| Gap còn lại | Ghi chú |
|-------------|---------|
| RAM bound (review v1 §4.4) | Cố ý deferred — OK vì proposal không claim bounded RAM |
| `error_message` on cap | 6.1 nên assert substring `worker_lost` |
| Delete pagination | Không có AC cho >1000 points (C.7) |
| E2E Beat registered | 6.5/6.6 unit + fake clock; chưa smoke Beat |
| First-delivery + redelivery matrix | Chưa có bảng ví dụ trong proposal (C.1) |

**Không cần `spec.md`** nếu `tasks.md` §6 là AC mirror — đồng bộ `proposal.md` line 44.

---

## F. Checklist trước “Go!” (v2)

- [ ] Sửa pointer `spec.md` → `tasks.md` §6 trong `proposal.md`
- [ ] Supersede hoặc sync **ADR-0008** với D1–D4 mới
- [ ] Bổ sung delivery matrix trong `proposal.md` (C.1)
- [ ] Validate `redelivered` trên Redis thật hoặc fallback counter (C.2)
- [ ] Guard delete-at-start theo `document.status` (C.5)
- [ ] Paginated Qdrant delete trong cleanup (C.7)
- [ ] Thêm `worker-beat` vào `docker-compose.yml` (C.8)
- [ ] (Khuyến nghị) Test batch-boundary citation quality (C.4)
- [ ] (Khuyến nghị) Ghi embed-phase RAM known gap trong proposal (C.3)

---

## Phụ lục: Trạng thái artifact (cập nhật v2)

| File | Trạng thái |
|------|------------|
| `proposal.md` | **Cập nhật** — contract chính; sửa line 44; thêm delivery matrix |
| `design.md` | **Cập nhật** — D1–D5 aligned với review v1 |
| `tasks.md` | **Cập nhật** — §6 AC testable |
| `specs/ingestion-resilience/spec.md` | **Không dùng** (lỗi thời) |
| `adr/0008-ingestion-oom-worker-lost-retry.md` | **Lệch** — cần supersede / sync |
| `review_spec_oom.md` | File này — v1 + v2 delta |

---

# Phần III — Review v3 (sau đồng bộ artifact, 2026-06-29)

**Hợp đồng hành vi:** `proposal.md` + `design.md` + `specs/ingestion-resilience/spec.md` + `tasks.md` §6. **ADR-0009** supersede ADR-0008.

## Verdict v3

| Tiêu chí | v2 | v3 |
|----------|----|----|
| Logic & edge cases | ~80% | **~95%** — delivery matrix, delete guard, paginated delete, `redelivered` test |
| Quy trình | Blocked ADR drift | **Unblocked** — ADR-0009 |
| AC / testability | tasks §6 | spec + tasks §6 đồng bộ (6.1b, 6.3b/c, 6.9) |

**Sẵn sàng "Go!"** cho `/openspec-to-beads` sau review nhanh delivery matrix (đảm bảo team hiểu first delivery + 3 redeliveries → fail lần redeliver thứ 4).

## Checklist §F — trạng thái v3

- [x] Pointer AC: `proposal.md` → `spec.md` + `tasks.md` §6
- [x] ADR-0009 supersede ADR-0008
- [x] Delivery matrix trong `proposal.md` (C.1)
- [x] Validate `redelivered` — `tasks.md` 6.1b + spec scenario + design D2 note (C.2)
- [x] Guard delete-at-start theo `document.status` (C.5)
- [x] Paginated Qdrant delete — `tasks.md` 3.3, spec scenario, 6.3b (C.7)
- [x] `beat` service trong compose — `tasks.md` 5.4 verify (C.8)
- [x] Batch-edge quality — proposal + spec scenario + `tasks.md` 6.9 khuyến nghị (C.4)
- [x] Embed-phase RAM gap — proposal + design Risks (C.3)
- [x] `error_message` `worker_lost` — `tasks.md` 6.1 (C.6)

## Phụ lục: Trạng thái artifact (v3)

| File | Trạng thái |
|------|------------|
| `proposal.md` | **Đồng bộ** — delivery matrix, gaps, delete guard, AC pointers |
| `design.md` | **Đồng bộ** — D2 semantics, paginated delete, redelivered note |
| `tasks.md` | **Đồng bộ** — 3.3–3.4, 6.1b, 6.3b/c, 6.9 |
| `specs/ingestion-resilience/spec.md` | **Đồng bộ** — scenarios bổ sung |
| `adr/0009-ingestion-resilience-physical-batching-redelivery-cap.md` | **accepted**, supersedes 0008 |
| `adr/0008-ingestion-oom-worker-lost-retry.md` | Historical — đọc 0009 thay thế |
| `review_spec_oom.md` | v1 + v2 + v3 |
