## Why



Nhân viên nội bộ, analyst và admin hiện phải tra cứu kho tài liệu một cách thủ công: tốn thời gian, không biết thông tin nằm ở file/trang nào, và không tin tưởng kết quả vì thiếu nguồn truy vết rõ ràng. Đồng thời tồn tại rủi ro lộ tài liệu cho sai vai trò. Luồng Ingestion đã index sẵn dữ liệu vào Qdrant (hybrid dense + sparse) kèm metadata quyền và truy vết, nhưng chưa có lớp Retrieval backend để khai thác. Change này xây **retrieval service thuần backend** — embed, semantic/hybrid search, re-ranking, phân quyền — trả về các chunk/document thô kèm metadata; và lớp **RAG orchestration** (backend) sinh câu trả lời có trích dẫn từ kết quả retrieval đó.



## What Changes



- Thêm **retrieval engine backend dùng chung**: embed query (dense Gemini `gemini-embedding-2` 768d + sparse BM25) → hybrid search Qdrant (RRF) với over-fetch → PostgreSQL re-check quyền (batch) → reranking → chuẩn hóa score → trả danh sách chunk thô kèm citation/evidence metadata.

- Thêm **lớp reranking pluggable** (BGE self-host mặc định, Cohere opt-in, `none` tắt) chạy **sau** PostgreSQL re-check để tránh rò rỉ dữ liệu ra bên thứ ba.

- Thêm **lớp RAG orchestration backend**: query rewriting cho follow-up, sinh câu trả lời grounded bằng `gemini-3.5-flash`, chống hallucination, citation format cố định — tiêu thụ output của retrieval service, không chứa logic UI.

- Expose **hai API surface backend**:

  - API search/retrieve: trả ranked chunks thô (không sinh câu trả lời tự nhiên).

  - API chat RAG: orchestration theo thread, trả answer + citations theo schema cố định.

- Enforce phân quyền **hai tầng**: filter `role_allowed` trong Qdrant **và** batch re-check `document_permissions` + `deleted_at` từ PostgreSQL trước reranker và trước khi trả chunk.

- Chuẩn hóa **score contract**: mọi chunk trả về có `normalized_score` (0.0–1.0) và `is_fallback` khi reranker fail-open về RRF.

- Xử lý edge cases backend: no-result, over-fetch khi PG loại nhiều candidate, degrade graceful khi Qdrant/embedding/reranker/LLM lỗi.

- **Audit truy vấn**: log user, query, chunk trả về, quyết định allow/deny, reranker, latency.



## Scope



### In scope

- Retrieval backend service: embed → Qdrant hybrid (RRF, over-fetch) → PG batch re-check → rerank → score normalization → trả chunk thô.

- RAG orchestration backend: rewrite query, gọi retrieval, truncate context, generate answer, abstain/clarify.

- Hai API surface backend (search + chat).

- Phân quyền hai tầng, audit log, degrade graceful.



### Out of scope

- **Toàn bộ giao diện người dùng** (chat box, streaming state trên UI, render component, citation panel) — thuộc change riêng.

- Per-user ACL (vẫn dùng phân quyền theo vai trò như ingestion).

- Đồng bộ lại payload Qdrant khi quyền thay đổi (v1 dựa vào re-check PostgreSQL).

- Semantic caching (đánh giá sau v1).

- Fine-tune embedding hoặc reranker model.

- Observability dashboard ngoài audit log cơ bản.



## Success Criteria



- **An toàn quyền (ưu tiên cao nhất)**: không bao giờ trả chunk/citation của tài liệu user không được phép; reranker bên thứ ba chỉ nhận chunk đã qua PG re-check.

- **Độ chính xác metadata**: citation/evidence lấy từ PostgreSQL, không chỉ tin Qdrant payload.

- **Score contract nhất quán**: `normalized_score` + `is_fallback` cho phép lớp RAG áp dụng confidence threshold đúng.

- **Đủ context sau lọc quyền**: over-fetch đảm bảo trả đủ `top_k` chunk sau PG re-check.

- **Chất lượng truy xuất**: recall@k, MRR, nDCG trên golden set nội bộ — methodology và ngưỡng tại `eval/retrieval/` (spec chỉ giữ gate zero-leak + contract đo offline).

- **Độ ổn định**: degrade graceful khi service phụ thuộc lỗi/timeout.



## Capabilities



### New Capabilities

- `document-retrieval`: backend retrieval service — embed query, hybrid search Qdrant (RRF) với over-fetch, batch PostgreSQL re-check quyền, reranking (sau re-check), score normalization, trả chunk/document thô kèm metadata. Không chứa logic UI hay sinh câu trả lời tự nhiên.

- `rag-chat`: backend RAG orchestration — tiêu thụ `document-retrieval`, query rewriting, context truncation, sinh answer grounded với citation format cố định, abstain/clarify, API contract rõ ràng cho partial success.



### Modified Capabilities

<!-- Không có capability nào tồn tại trước đó (openspec/specs/ rỗng). -->



## Impact



- **Backend (FastAPI/Python)**: mở rộng `RetrievalService`, thêm reranker pluggable, search API, RAG orchestration API.

- **Phụ thuộc sẵn có**:

  - Qdrant collection `SmartCorpe` + `hybrid_search` (RRF).

  - `EmbeddingService`: dense Gemini `gemini-embedding-2` (768d, Cosine) + sparse `Qdrant/bm25`.

  - PostgreSQL: `documents`, `document_permissions`, `document_citations`, `document_evidence`.

  - Auth / user-roles, `messages` / `threads`, LLM `gemini-3.5-flash`.

- **Phụ thuộc MỚI**: reranker pluggable (BGE self-host mặc định, Cohere opt-in).

- **Audit/Observability**: log truy vấn retrieval và chat.

- **Phi chức năng**: p95 < 1.5s cho API search/retrieve; p95 < 5s cho API chat RAG (end-to-end backend).


