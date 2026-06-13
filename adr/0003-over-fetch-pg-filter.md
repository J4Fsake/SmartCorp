# 0003. Over-fetch to compensate PG permission filter

- Status: accepted
- Date: 2026-06-10
- Capability: document-retrieval

## Interview soundbite

Qdrant over-fetch với `limit = top_k × 3` vì PostgreSQL permission filter có thể loại phần lớn candidate — không over-fetch thì user chỉ nhận 1/20 chunk dù Qdrant tìm đủ.

## 1. Ngữ cảnh (Context)

Sau Qdrant hybrid search, batch PostgreSQL re-check lọc chunk theo `document_permissions` và `deleted_at`. Tỷ lệ loại có thể cao khi user có quyền hẹp. Pipeline order (ADR-0002) đặt PG sau Qdrant nên cần cơ chế bù mất mát candidate.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Query Qdrant đúng `top_k` | Đơn giản, ít tải Qdrant | Trả thiếu chunk khi PG loại nhiều | Loại |
| 2 | Lặp Qdrant đến đủ `top_k` | Chính xác hơn khi deny rate cao | Nhiều round-trip, latency cao | Loại |
| 3 | Over-fetch một lần: `top_k × multiplier` | Một query Qdrant, đủ candidate cho PG lọc | Tăng tải Qdrant/reranker; multiplier cần tune | **Chọn** |
| 4 | Filter quyền hoàn toàn trong Qdrant payload | Không cần PG re-check | Payload stale khi quyền đổi; không đủ tin cậy v1 | Loại |

## 3. Quyết định (Decision)

- Qdrant query SHALL dùng `limit = top_k * OVERFETCH_MULTIPLIER` (mặc định multiplier = 3).
- PG re-check SHALL dùng **một batch query** `WHERE document_id IN (...)` kết hợp `document_permissions` + `deleted_at IS NULL`.
- Sau lọc, trả đủ `top_k` chunk nếu có; nếu thiếu, trả số lượng thực có — MUST NOT fabricate chunk.

## 4. Hệ quả (Consequences)

### Lợi ích

- Tránh N+1 query tới PostgreSQL.
- Đủ context sau lọc quyền trong đa số trường hợp thực tế.

### Trade-offs / điểm yếu

- Tăng latency và chi phí rerank (nhiều candidate hơn).
- Multiplier cố định có thể không đủ nếu deny rate rất cao.

### Rủi ro và giảm thiểu

- [Deny rate cao, vẫn thiếu chunk] → Tăng `OVERFETCH_MULTIPLIER` qua config; theo dõi PG deny count trong audit log

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Module / service | `server/app/core/retrieval.py`, `server/app/services/qdrant_service.py` |
| Config | `OVERFETCH_MULTIPLIER` (default 3) |
| OpenSpec spec | `openspec/changes/retrieval-pipeline/specs/document-retrieval/spec.md` |
| Change nguồn | `openspec/changes/retrieval-pipeline/` |

## Related

- ADR liên quan: ADR-0002, ADR-0005
- Spec: `document-retrieval`
