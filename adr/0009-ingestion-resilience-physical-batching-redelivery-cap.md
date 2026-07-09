# 0009. Ingestion resilience — physical batching, redelivery cap, deferred upsert

- Status: accepted, supersedes ADR-0008
- Date: 2026-06-29
- Capability: ingestion-resilience
- Supersedes: ADR-0008

## Interview soundbite

Chúng ta không thể catch SIGKILL nên cap redelivery bằng Redis chỉ khi Celery báo `redelivered`, fail-fast trước khi download, và cắt PDF vật lý từng batch bằng `pypdf` — không dựa `starting_page_number`. Qdrant upsert defer đến cuối; cleanup xóa points, không chỉ `role_allowed=[]`.

## 1. Ngữ cảnh (Context)

- ADR-0008 mô tả batching và counter ở mức đúng hướng nhưng thiếu chi tiết: `starting_page_number` không đủ giới hạn RAM; counter `INCR` mọi delivery gây false positive; cleanup hiện tại không xóa Qdrant points; claim all-or-nothing không khớp code embed incremental.
- Review kiến trúc (`review_spec_oom.md`) và đối chiếu code xác nhận các gap trên trước implement.
- Ràng buộc ADR-0001 giữ nguyên: Celery + Redis, không migration DB cho counter.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Physical PDF slice (`pypdf` → `BytesIO` per batch) | Peak RAM parse thực sự giới hạn theo subset | Vẫn có thể `read()` whole file một lần | **Chọn** |
| 2 | Chỉ `starting_page_number` trên full PDF | Ít code | unstructured thường parse từ trang đó đến EOF | **Loại** |
| 3 | INCR counter mọi task delivery | Đơn giản | Catchable fail + re-enqueue bị chặn oan | **Loại** |
| 4 | INCR chỉ khi `redelivered=True` | Đúng semantics worker-lost | Cần test Celery mock | **Chọn** |
| 5 | Cleanup `role_allowed=[]` | Nhanh | Orphan points; retrieval leak risk | **Loại** |
| 6 | `_delete_document_qdrant_payload` + defer upsert | Point count = 0 khi `failed` | Embed defer tăng peak RAM tạm thời | **Chọn** |
| 7 | Redis down → treat as attempt 1 | Ingestion tiếp tục | Vòng OOM vô hạn quay lại | **Loại** |
| 8 | Redis down → fail closed | An toàn | Phụ thuộc Redis uptime | **Chọn** |

## 3. Quyết định (Decision)

SmartCope ingestion pipeline SHALL:

1. **Physical batch parse:** Mỗi batch tối đa `INGESTION_MAX_PAGES_PER_BATCH` trang = subset PDF riêng qua `pypdf` → `partition_pdf` trên subset; batches chạy tuần tự.
2. **Worker-lost cap:** Redis key `smartcope:ingestion:worker_lost:{document_id}` chỉ `INCR` khi `delivery_info['redelivered']`; `INGESTION_RETRY_MAX_ATTEMPTS=N` = N lần heavy work; lần N+1 fail-fast **trước** `processing` và download; `return` ack (không `raise`); xóa key khi `ready` hoặc catchable `failed`.
3. **Redis fail closed:** Không chạy heavy work khi không đọc/ghi counter được.
4. **Deferred index:** Upsert Qdrant + replace citations chỉ sau khi embed xong toàn bộ chunks; failure ⇒ delete points (`_delete_document_qdrant_payload`).
5. **Stale watchdog:** Predicate dựa `job.updated_at` heartbeat + `INGESTION_WATCHDOG_SCAN_BATCH_SIZE`; Beat 5 phút.
6. **Scope v1:** Giảm OOM parse stage + terminal `failed`; không guarantee success mọi PDF; whole-file `read()` và embed OOM là known gaps.

## 4. Hệ quả (Consequences)

### Lợi ích

- Poison PDF không loop vô hạn; false positive counter giảm.
- Parse RAM bound thực tế hơn ADR-0008.
- `failed` document không còn orphan Qdrant points (khi implement đúng).

### Trade-offs / điểm yếu

- Defer upsert có thể tăng peak RAM ở embed phase.
- File lớn nhiều batch → wall-clock tăng; head-of-line ~ `N × oom_cycle` vẫn có trước cap.
- Chunk semantic tại batch boundary chưa tối ưu (Phase 2).

### Rủi ro và giảm thiểu

- [5 trang hi_res vẫn OOM] → Hạ `INGESTION_MAX_PAGES_PER_BATCH`; cap → `failed`.
- [Watchdog false positive] → Heartbeat `updated_at` mỗi batch/stage.
- [Redis outage halt ingest] → Alert; Redis đã required cho Celery.

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Physical slice + parse loop | `server/app/services/chunking_service.py`, `ingestion_service.py` |
| Redelivery counter + task order | `server/app/tasks/ingestion_tasks.py` |
| Qdrant delete cleanup | `server/app/routers/items.py` (`_delete_document_qdrant_payload`), shared helper |
| Beat + watchdog | `server/app/core/celery_app.py`, `server/app/tasks/` |
| Config | `INGESTION_MAX_PAGES_PER_BATCH`, `INGESTION_RETRY_MAX_ATTEMPTS`, `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS`, `INGESTION_WATCHDOG_SCAN_BATCH_SIZE` |
| Spec | `openspec/changes/fix-ingestion-oom-worker-lost-retry/specs/ingestion-resilience/spec.md` |

## Related

- Supersedes: ADR-0008
- ADR liên quan: ADR-0001
- Spec: `ingestion-resilience`
- Review nguồn: `openspec/changes/fix-ingestion-oom-worker-lost-retry/review_spec_oom.md`
