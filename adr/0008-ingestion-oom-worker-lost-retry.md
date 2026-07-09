# 0008. Ingestion OOM prevention and worker-lost retry cap

- Status: accepted
- Date: 2026-06-29
- Capability: ingestion-resilience

## Interview soundbite

PDF ingestion OOM-kills workers and Celery requeues forever because SIGKILL never hits our `except`. We batch `partition_pdf` by page range to cap RAM and use a Redis delivery counter so the same document fails cleanly after N worker crashes instead of looping.

## 1. Ngữ cảnh (Context)

- Worker `ForkPoolWorker-N` bị SIGKILL khi `partition_pdf` rasterize toàn bộ PDF (`hi_res`/OCR) — peak RAM tỉ lệ với số trang, không phải kích thước file.
- Task Celery `process_document_ingestion` dùng `acks_late=True` + `reject_on_worker_lost=True` nhưng không có giới hạn redelivery → vòng lặp OOM vô hạn; `documents.status` kẹt `processing`.
- `INGESTION_MAX_PAGES_PER_BATCH` và `INGESTION_RETRY_MAX_ATTEMPTS` đã có trong config nhưng chưa được wire.
- Ràng buộc ADR-0001: giữ Celery + Redis cho async ingestion; không thêm store song song; permission/citation contract không đổi.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Page batching (`pypdf` + `partition_pdf` page range) | Giới hạn cứng peak RAM; tái dùng config sẵn có | Tăng thời gian xử lý file lớn | **Chọn (v1)** |
| 2 | Tăng Docker `mem_limit` / tắt OCR toàn cục | Nhanh cho ops | Không sửa bug deterministic OOM; giảm chất lượng | Loại — chỉ mitigation |
| 3 | Redis counter + cap trước heavy work | Không migration DB; chặn vòng lặp SIGKILL | Phụ thuộc Redis | **Chọn (v1)** |
| 4 | Cột retry trên `ingestion_jobs` (PostgreSQL) | Durable trong DB | Migration + race khi worker restart | Loại cho v1 |
| 5 | Smart per-page routing (PyMuPDF) | Tối ưu cost/speed trung bình | Heuristic + dep mới | **Phase 2** |

## 3. Quyết định (Decision)

SmartCope ingestion pipeline SHALL:

1. **Batch PDF parse:** Process PDFs in batches of at most `INGESTION_MAX_PAGES_PER_BATCH` pages (default 5) using `partition_pdf` with page-range parameters; merge elements with correct page metadata before chunk/embed.
2. **Cap worker-lost retries:** Increment Redis key `smartcope:ingestion:worker_lost:{document_id}` at task start; if count exceeds `INGESTION_RETRY_MAX_ATTEMPTS` (default 3), MUST mark `documents` and `ingestion_jobs` as `failed` without running extract — SIGKILL MUST NOT be required for terminal failure.
3. **Stale watchdog:** A `maintenance` queue task MUST fail jobs stuck in processing longer than `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS` (default 1800).
4. **All-or-nothing ingest:** MUST NOT upsert Qdrant or persist citations until all batches succeed; partial failure MUST trigger cleanup and `failed` state.
5. **v1 PDF lib:** Use `pypdf` for page count/ranges; PyMuPDF reserved for Phase 2 smart routing.

## 4. Hệ quả (Consequences)

### Lợi ích

- Poison PDF không còn block pipeline vô hạn.
- Admin thấy `failed` có message thay vì `processing` mãi.
- Peak RAM có upper bound cho multi-page PDF trong budget Docker mặc định.

### Trade-offs / điểm yếu

- File lớn xử lý lâu hơn (nhiều lần gọi `partition_pdf`).
- Chưa tối ưu trung bình RAM/latency như smart routing (Phase 2).

### Rủi ro và giảm thiểu

- [Redis down lúc task start] → Fail closed hoặc log + conservative behavior; Redis là dependency sẵn có của Celery.
- [False positive stale watchdog] → Timeout 1800s env-tunable.
- [Counter không reset sau success] → Xóa Redis key khi job `ready`.

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Celery task + counter pre-flight | `server/app/tasks/ingestion_tasks.py` |
| Page batch loop | `server/app/services/ingestion_service.py`, `server/app/services/chunking_service.py` |
| Config | `INGESTION_MAX_PAGES_PER_BATCH`, `INGESTION_RETRY_MAX_ATTEMPTS`, `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS` in `server/app/core/config.py` |
| Stale watchdog | New task on `maintenance` queue in `server/app/tasks/` |
| Dependency | `pypdf` in `server/requirements.txt` |
| OpenSpec spec | `openspec/changes/fix-ingestion-oom-worker-lost-retry/specs/ingestion-resilience/spec.md` |
| Change nguồn | `openspec/changes/fix-ingestion-oom-worker-lost-retry/` |

## Related

- ADR liên quan: ADR-0001 (Celery + Redis async ingestion)
- Spec: `ingestion-resilience`
