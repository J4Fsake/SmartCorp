# 0002. Retrieval pipeline order with permission gate

- Status: accepted
- Date: 2026-06-10
- Capability: document-retrieval

## Interview soundbite

Chúng ta push danh sách `document_id` được phép xuống Qdrant như một `must` filter (allowlist push-down), rồi mới chạy hybrid search trong tập đó, sau đó batch PostgreSQL permission re-check, rồi mới rerank — không bao giờ đảo thứ tự — để API reranker bên thứ ba (như Cohere) không bao giờ nhận chunk nội bộ chưa được kiểm quyền, và để query không trả rỗng khi tài liệu được phép là thiểu số trong corpus cùng role tag.

## 1. Ngữ cảnh (Context)

Retrieval phải trả về chunk được xếp hạng trong khi enforce phân quyền theo vai trò. Reranker (đặc biệt Cohere) là dịch vụ bên thứ ba. ADR-0001 đã chọn Qdrant hybrid + PostgreSQL permissions; change retrieval-pipeline cần chốt thứ tự pipeline bất biến.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | PG check → Qdrant → Rerank | Kiểm quyền sớm nhất | PostgreSQL không phù hợp semantic ranking; khó scale vector search | Loại |
| 2 | Qdrant → Rerank → PG check | Recall tốt trước khi rerank | Gửi nội dung nội bộ chưa kiểm duyệt ra API bên thứ ba | Loại |
| 3 | Allowlist push-down → Qdrant → PG batch re-check → Rerank | Cân bằng recall vector + an toàn quyền; search chạy trong tập được phép | PG vẫn có thể loại candidate → cần over-fetch (ADR-0003) | **Chọn** |

## 3. Quyết định (Decision)

Pipeline retrieval SHALL tuân thứ tự cố định:

```
Embed → Allowlist push-down (document_id) → Qdrant hybrid (over-fetch) → PostgreSQL batch re-check → Reranker → Score normalize → Return chunks
```

Reranker MUST NOT được gọi trước PostgreSQL re-check.

Qdrant hybrid search SHALL được giới hạn bằng `must` filter `document_id` theo `RetrievalContract.allowed_document_ids` (allowlist push-down). Over-fetch là đệm recall **trong** tập đã được phép, KHÔNG phải cơ chế quyết định phân quyền. PostgreSQL batch re-check vẫn là chốt chặn cuối cùng.

## 4. Hệ quả (Consequences)

### Lợi ích

- Không rò rỉ nội dung nội bộ chưa authorized ra bên thứ ba.
- Ranh giới security rõ ràng, dễ audit.
- Query không trả rỗng khi tài liệu được phép là thiểu số trong corpus cùng role tag — search luôn xếp hạng trong tập được phép.

### Trade-offs / điểm yếu

- Thêm latency từ batch PG query sau Qdrant.
- Số chunk sau PG filter có thể ít hơn `top_k` nếu không over-fetch.

### Rủi ro và giảm thiểu

- [PG filter loại nhiều candidate] → Allowlist push-down giới hạn search trong tập được phép; over-fetch multiplier (ADR-0003) là đệm recall trong tập đó.
- [Tài liệu được phép là thiểu số trong corpus cùng role tag] → Allowlist push-down đảm bảo candidate luôn từ tập được phép, không bị chunk unauthorized-but-similar lấn chỗ.
- [Payload Qdrant stale về quyền] → PG re-check là chốt chặn cuối cùng

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Module / service | `server/app/core/retrieval.py` |
| API | `POST /api/retrieve` |
| Config | `OVERFETCH_MULTIPLIER`, `RETRIEVAL_RERANKER` |
| OpenSpec spec | `openspec/changes/retrieval-pipeline/specs/document-retrieval/spec.md` |
| Change nguồn | `openspec/changes/retrieval-pipeline/` |

## Related

- ADR liên quan: ADR-0001, ADR-0003, ADR-0005
- Spec: `document-retrieval`
