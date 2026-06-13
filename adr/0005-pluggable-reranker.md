# 0005. Pluggable reranker with BGE default

- Status: accepted
- Date: 2026-06-10
- Capability: document-retrieval

## Interview soundbite

Reranker pluggable (`bge|cohere|none`), mặc định BGE self-host — chỉ chạy trên chunk đã PG-approved, fail-open về RRF với `is_fallback=true` khi lỗi.

## 1. Ngữ cảnh (Context)

Sau Qdrant và PG re-check (ADR-0002), cần cải thiện ranking trước khi trả chunk. Cohere là API bên thứ ba; BGE có thể self-host. Cần interface thống nhất và degrade graceful.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Chỉ RRF, không rerank | Không dependency thêm | Chất lượng ranking thấp hơn trên golden set | Loại (dùng `none` để rollback) |
| 2 | Cohere mặc định | Chất lượng cao, không vận hành model | Chi phí API; egress dữ liệu (dù đã PG-filter) | Loại làm default |
| 3 | BGE self-host mặc định, Cohere opt-in | Kiểm soát dữ liệu; không phụ thuộc API | Vận hành model; latency GPU/CPU | **Chọn** |
| 4 | Rerank trước PG check | Ranking tốt hơn trên full set | Vi phạm security gate ADR-0002 | Loại |

## 3. Quyết định (Decision)

- Interface: `Reranker.rerank(query, candidates) -> ranked_candidates`.
- Config: `RETRIEVAL_RERANKER=bge|cohere|none` (mặc định `bge`).
- Rerank SHALL chỉ trên tập đã PG-approved, tối đa `RERANK_K` (mặc định 30), cắt `top_k` (mặc định 10).
- Khi reranker lỗi/timeout: fail-open về RRF order với `is_fallback=true` (ADR-0004).

## 4. Hệ quả (Consequences)

### Lợi ích

- Linh hoạt chọn provider; rollback nhanh bằng `RETRIEVAL_RERANKER=none`.
- BGE default giảm phụ thuộc API bên thứ ba.

### Trade-offs / điểm yếu

- BGE cần quyết định triển khai in-process vs sidecar (open question).
- Cohere opt-in vẫn có chi phí và latency mạng.

### Rủi ro và giảm thiểu

- [Cohere egress] → Chỉ sau PG re-check; opt-in qua config
- [Reranker timeout] → Fail-open RRF + `is_fallback=true`

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Module / service | `server/app/services/reranker/core.py` |
| Config | `RETRIEVAL_RERANKER`, `RERANK_K` |
| Eval | `eval/retrieval/` (so sánh none/bge/cohere) |
| OpenSpec spec | `openspec/changes/retrieval-pipeline/specs/document-retrieval/spec.md` |
| Change nguồn | `openspec/changes/retrieval-pipeline/` |

## Related

- ADR liên quan: ADR-0002, ADR-0004
- Spec: `document-retrieval`
