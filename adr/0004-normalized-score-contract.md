# 0004. Normalized score and fallback flag contract

- Status: accepted
- Date: 2026-06-10
- Capability: document-retrieval

## Interview soundbite

Mọi chunk trả về có `normalized_score` (0–1) và `is_fallback` vì RRF rank score và reranker score không cùng thang đo — lớp RAG cần contract thống nhất để quyết định abstain.

## 1. Ngữ cảnh (Context)

Hybrid search dùng RRF fusion; reranker (BGE/Cohere) trả score khác hệ quy chiếu. Lớp RAG cần confidence gating nhất quán. Reranker có thể fail-open về thứ tự RRF gốc.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Trả raw RRF + raw reranker score | Giữ nguyên tín hiệu gốc | Client/RAG phải biết nguồn score; khó so sánh cross-request | Loại |
| 2 | Chỉ dùng reranker score, bỏ RRF khi rerank OK | Đơn giản khi rerank thành công | Mất contract khi reranker fail | Loại |
| 3 | `normalized_score` + `is_fallback` flag | Một contract cho mọi path; RAG biết khi nào threshold khác | Cần thuật toán normalize; threshold tune qua eval | **Chọn** |

## 3. Quyết định (Decision)

Mỗi chunk trong retrieval response SHALL có:

- `normalized_score`: float 0.0–1.0, chuẩn hóa từ reranker score hoặc RRF rank.
- `is_fallback`: `true` khi reranker lỗi/timeout và hệ thống dùng thứ tự RRF gốc; `false` khi reranker thành công hoặc `RETRIEVAL_RERANKER=none`.

Lớp RAG SHALL dùng `is_fallback` để chọn confidence threshold phù hợp (threshold thấp hơn hoặc abstain khi fallback).

## 4. Hệ quả (Consequences)

### Lợi ích

- Contract thống nhất giữa retrieval và RAG.
- RAG có thể degrade an toàn khi reranker fail.

### Trade-offs / điểm yếu

- Ngưỡng abstain cần baseline từ `eval/retrieval/` — chưa chốt số cố định v1.
- Normalize có thể làm mất một phần interpretability của raw score.

### Rủi ro và giảm thiểu

- [Threshold sai khi fallback] → Threshold riêng cho `is_fallback=true` ở rag-chat; đo qua eval

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Module / service | `server/app/core/retrieval.py`, `server/app/schemas/retrieval.py` |
| Config | `RETRIEVAL_RERANKER`, `CONFIDENCE_THRESHOLD` |
| OpenSpec spec | `openspec/changes/retrieval-pipeline/specs/document-retrieval/spec.md`, `rag-chat/spec.md` |
| Change nguồn | `openspec/changes/retrieval-pipeline/` |

## Related

- ADR liên quan: ADR-0005, ADR-0006
- Spec: `document-retrieval`, `rag-chat`
