# 0011. Vietnamese text normalization for retrieval

- Status: accepted
- Date: 2026-07-09
- Capability: document-retrieval

## Interview soundbite

User hay gõ tiếng Việt không dấu trong khi PDF có dấu — ta chuẩn hóa Unicode NFC và fold dấu cho nhánh sparse trước khi embed, áp dụng đồng bộ ở ingest lẫn query, rồi re-ingest corpus.

## 1. Ngữ cảnh (Context)

BM25 (`Qdrant/bm25`) không có word segmentation tiếng Việt; khớp literal phụ thuộc ký tự. Dense embedding (`gemini-embedding-2`) chịu cross-lingual/diacritic tốt hơn nhưng không thay thế keyword leg. SmartCope là hệ thống song ngữ (VI + EN); change này chỉ thêm normalize VI-specific cho sparse leg — text EN chỉ qua NFC + whitespace collapse, không fold dấu. Không có bước normalize nào trong `RetrievalService.search()` hay `ingestion_service` embed path. Query `nghi phep` và chunk `nghỉ phép` có thể không khớp sparse nếu không fold dấu nhất quán.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Chỉ normalize query | Không re-ingest | Index cũ vẫn asymmetric; sparse leg ingest/query lệch | Loại |
| 2 | Normalize query + ingest embed; giữ `content` gốc trong payload | Đồng bộ; citation hiển thị đúng | Bắt buộc re-ingest | **Chọn** |
| 3 | Thêm underthesea segmenter | Tokenization tốt hơn | Dependency mới; scope lớn | Loại (v1) |
| 4 | Dual-index (có dấu / không dấu) | Recall cao | Phức tạp storage và ingest | Loại |

## 3. Quyết định (Decision)

- Hệ thống SHALL cung cấp `server/app/helpers/text_normalize.py` với:
  - `normalize_for_dense(text)`: NFC + whitespace collapse.
  - `normalize_for_sparse(text)`: NFC + Vietnamese diacritic folding (ASCII).
- Ingestion SHALL embed từ text đã normalize; Qdrant payload field `content` SHALL giữ bản gốc parsed cho hiển thị/citation.
- Retrieval SHALL normalize query trước `embed_dense` và `embed_sparse`.
- Sau deploy behavior mới, operators MUST re-ingest tất cả document `status=ready`.

## 4. Hệ quả (Consequences)

### Lợi ích

- Query không dấu khớp chunk có dấu qua sparse leg.
- Hành vi nhất quán ingest/query.
- Đường EN không bị thay đổi semantic (ASCII text chỉ NFC + whitespace).

### Trade-offs / điểm yếu

- Fold dấu có thể gộp từ đồng âm trên sparse leg; dense leg vẫn phân biệt.
- Re-ingest tốn thời gian và tài nguyên Celery.

### Rủi ro và giảm thiểu

- [Corpus chưa re-ingest] → runbook trong tasks.md; check document version/effective_date sau re-ingest.
- [Normalize khác nhau giữa worker và API] → import cùng helper module.

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Helper | `server/app/helpers/text_normalize.py` |
| Query | `server/app/core/retrieval.py` → `search()` |
| Ingest | `server/app/services/ingestion_service.py` |
| Re-ingest | maintenance script / Celery task (tasks.md) |
| OpenSpec spec | `openspec/specs/document-retrieval/spec.md` |
| Change nguồn | `openspec/changes/fix-vietnamese-retrieval/` |

## Related

- ADR liên quan: ADR-0010, ADR-0002
- Spec: `document-retrieval`
