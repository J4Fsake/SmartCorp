## Context



Luồng Ingestion đã index dữ liệu vào Qdrant collection `SmartCorpe` (hybrid dense + sparse). Hằng số kỹ thuật chi tiết nằm ở `docs/summary_retrieval.md`. Change này chỉ định nghĩa **backend retrieval + RAG orchestration** — không bao gồm bất kỳ concern UI nào.



Codebase tái dùng: `QdrantService.hybrid_search`, `EmbeddingService`, `RetrievalService`, `ChatbotContractService`/`RetrievalContract`, `VersionResolver`, prompt `chatbot_rewrite`/`chatbot_router`/`chatbot_clarify`, `get_document_citations`/`get_document_evidence`.



**Ràng buộc cứng**: embed đúng `gemini-embedding-2` 768d; phân quyền hai tầng; citation/evidence từ DB; **thứ tự pipeline bất biến: Qdrant → PostgreSQL re-check → Reranker**.



## Goals / Non-Goals



**Goals:**



- Retrieval backend service: embed → Qdrant over-fetch → PG batch re-check → rerank → normalize score → trả chunk thô.

- Reranker pluggable (`RETRIEVAL_RERANKER=bge|cohere|none`), mặc định BGE self-host.

- Score contract: `normalized_score` (0.0–1.0) + `is_fallback` flag.

- RAG orchestration backend: rewrite → retrieve → truncate → generate → abstain.

- Hai API backend: search/retrieve và chat RAG.

- Audit log và degrade graceful.



**Non-Goals:**



- Mọi giao diện người dùng (chat UI, search list, loading/streaming state trên client).

- Semantic cache v1.

- Per-user ACL; re-sync Qdrant payload khi quyền đổi.

- Fine-tune model; observability dashboard.



## Decisions



### D1 — Pipeline order: Qdrant → PostgreSQL → Reranker



**Quyết định**: Luồng bắt buộc:



```

Embed → Qdrant hybrid (over-fetch) → PG batch re-check → Reranker → Score normalize → Return chunks

```



Reranker (đặc biệt Cohere) **không được** gọi trước PG re-check.



**Vì sao**: Tránh gửi nội dung nội bộ chưa kiểm duyệt quyền ra API bên thứ ba.



### D2 — Allowlist push-down + over-fetch để bù PG filter loss

**Quyết định**: Qdrant query PHẢI kèm `must` filter `document_id` theo `contract.allowed_document_ids` (push-down), để hybrid search chỉ xếp hạng candidate **trong tập tài liệu được phép**. Trên tập đã giới hạn đó, over-fetch `limit = top_k * OVERFETCH_MULTIPLIER` (mặc định multiplier = 3) chỉ là **đệm recall**, KHÔNG phải cơ chế quyết định phân quyền. PG re-check dùng **một batch query** `WHERE document_id IN (...)` kết hợp `document_permissions` + `deleted_at IS NULL` làm chốt chặn cuối. Sau lọc, lấy đủ `top_k` chunk; nếu vẫn thiếu, trả số lượng có được (không fabricate).

**Vì sao**: Tránh N+1 query và tránh trả 1/20 chunk khi PG loại 19/20.

**Sửa lỗi (2026-06-12)**: Bản triển khai ban đầu CHỈ lọc Qdrant theo `role_allowed`/`is_active`/`effective_date`, KHÔNG push `document_id`. Khi tài liệu được phép là thiểu số trong corpus cùng role tag, Qdrant trả top-N giống nhất trên toàn corpus, PG re-check loại sạch (`pg_deny_count=20`, `chunks=[]`) dù tài liệu được phép có thể trả lời được query. Over-fetch xác suất không cứu được trường hợp biên này — cần push-down. `RetrievalContract.to_qdrant_filter()` đã có sẵn allowlist nhưng chưa được wire vào `hybrid_search`.



### D3 — Score normalization và fallback flag



**Quyết định**: Mỗi chunk trong response có:

- `normalized_score`: float 0.0–1.0, chuẩn hóa từ reranker score hoặc RRF rank.

- `is_fallback`: `true` khi reranker lỗi/timeout và hệ thống dùng thứ tự RRF gốc; `false` khi reranker thành công hoặc `RETRIEVAL_RERANKER=none`.



Lớp RAG dùng `is_fallback` để chọn confidence threshold phù hợp (threshold thấp hơn hoặc abstain khi fallback).



**Vì sao**: RRF score và reranker score không cùng hệ quy chiếu — cần contract thống nhất.



### D4 — Reranker pluggable, mặc định BGE self-host



**Quyết định**: Interface `Reranker.rerank(query, candidates) -> ranked_candidates`. Config `RETRIEVAL_RERANKER=bge|cohere|none`. Fail-open về RRF order với `is_fallback=true`.



**Cơ chế**: Rerank trên tập đã PG-approved, tối đa `RERANK_K` (mặc định 30), cắt `top_k` (mặc định 10).



### D5 — Tái dùng `RetrievalService`, refactor pipeline steps



**Quyết định**: Mở rộng `RetrievalService` thay vì engine mới. Chèn over-fetch, batch PG check, rerank, score normalize vào pipeline hiện có.



### D6 — RAG orchestration (backend only)



**Quyết định**:

- Rewrite follow-up qua `chatbot_rewrite`/`chatbot_router`/`chatbot_clarify`.

- Gọi retrieval service, nhận chunks với `normalized_score`/`is_fallback`.

- Truncate context: tối đa `MAX_CONTEXT_TOKENS` (mặc định 30.000), ưu tiên chunk score cao nhất.

- Citation format bắt buộc trong system prompt: `[n]` inline + JSON `citations[]` trong response.

- Abstain khi no-result hoặc `normalized_score` dưới threshold (threshold khác khi `is_fallback=true`).

- LLM: `gemini-3.5-flash`. Hỗ trợ **token streaming qua API** (SSE) — contract backend, không mô tả UI.



**Partial success**: Khi retrieval OK nhưng LLM lỗi → response `status: "partial_success"`, `answer: null`, `retrieved_chunks` + `error` object — không dùng `MAY`.



### D7 — Hai API surface backend



- `POST /api/retrieve` (hoặc tương đương): input query + `top_k`; output ranked chunks thô.

- `POST /api/chat` (hoặc `/chatbot/ask`): input thread + message; output answer/citations hoặc abstain/error schema.



### D8 — Audit log



Log: user, query, chunk ids trả về, PG deny count, reranker, `is_fallback`, latency. Không log rewritten query ở lớp retrieval (chỉ ở rag-chat).



### D9 — Degrade graceful



- Embedding/Qdrant lỗi → error, không trả chunk.

- Reranker lỗi → fail-open RRF + `is_fallback=true`.

- LLM lỗi (rag-chat) → `partial_success` schema với chunks đã retrieve.



## Risks / Trade-offs



- **[PG filter loại nhiều candidate]** → Push-down `document_id` allowlist vào Qdrant (D2) để search chỉ chạy trong tập được phép; over-fetch multiplier 3 là đệm recall trong tập đó, có thể tăng nếu deny rate cao.
- **[Tài liệu được phép là thiểu số trong corpus cùng role tag]** → Allowlist push-down (D2) đảm bảo candidate luôn từ tập được phép, không bị chunk unauthorized-but-similar lấn chỗ.

- **[Score threshold sai khi fallback]** → `is_fallback` flag + threshold riêng ở rag-chat.

- **[Cohere egress]** → Chỉ sau PG re-check; opt-in qua config.

- **[Latency cascade rag-chat]** → SSE streaming ở API generate step; semantic cache ngoài scope v1.

- **[Context overflow]** → `MAX_CONTEXT_TOKENS` + truncation algorithm.

- **[Payload Qdrant stale]** → PG re-check là chốt chặn cuối.



## Retrieval Evaluation

Đánh giá chất lượng retrieval **tách khỏi spec** (contract runtime) và sống tại `eval/retrieval/`. Spec chỉ giữ gate testable (zero leak, fields đủ để đo offline); ngưỡng số và golden set nằm ở eval plan.

### Phạm vi đánh giá

| Lớp | Đo gì | Nằm ở đâu |
| --- | --- | --- |
| `document-retrieval` | Ranking quality, RBAC leak | `eval/retrieval/` |
| `rag-chat` | Faithfulness, citation accuracy (phase 2) | `eval/rag/` (sau, ngoài scope change này) |

### Framework v1

- **Golden set nội bộ**: `eval/retrieval/golden_retrieval.jsonl` — query + `expected_document_ids` / `expected_chunk_ids` + `role` + `language`.
- **Metrics**: `recall@k`, `MRR`, `nDCG@k` qua **ranx** hoặc **pytrec_eval** (Python, không phụ thuộc LLM judge).
- **Harness**: pytest script gọi `RetrievalService` / retrieve API, so sánh với ground truth, đọc ngưỡng từ `thresholds.yaml`.
- **So sánh config**: `RETRIEVAL_RERANKER=none|bge|cohere` trên cùng golden set.

### Không dùng làm gate chính

- **BEIR / MTEB**: chỉ tham khảo khi chọn embedding model; không phản ánh tài liệu nội bộ, RBAC, chunking thực tế.
- **RAGAS**: dành cho `rag-chat` end-to-end, không thay thế đánh giá retrieval thuần.

### RBAC trong eval

Mỗi test case gắn `role`. Bắt buộc có **negative cases** (user không có quyền → 0 chunk từ doc bị cấm). Metric `unauthorized_leak_rate` phải = 0.

### Báo cáo theo biến thể pipeline

Khi chạy eval, ghi rõ: reranker config, `is_fallback` rate, over-fetch multiplier. So sánh MRR/recall trước và sau rerank.

### Liên kết tài liệu

- Methodology + cách chạy: `eval/retrieval/README.md`
- Ngưỡng số: `eval/retrieval/thresholds.yaml`
- Implementation tasks: `tasks.md` (khi tạo)



## Migration Plan



- Bổ sung tính năng, không migration schema bắt buộc cho đọc retrieval.

- Config: `RETRIEVAL_RERANKER`, `OVERFETCH_MULTIPLIER`, `RERANK_K`, `MAX_CONTEXT_TOKENS`.

- Rollback: `RETRIEVAL_RERANKER=none`; tắt endpoint qua feature flag.



## Open Questions



- Ngưỡng `normalized_score` abstain (bình thường vs `is_fallback`) — chốt sau khi có baseline từ `eval/retrieval/` (xem `tasks.md`).

- BGE triển khai in-process vs sidecar.

- Audit log: bảng PG mới vs structured app log.


