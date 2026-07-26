## Context

SmartCope dùng hybrid retrieval (dense Gemini `gemini-embedding-2` 768d + sparse `Qdrant/bm25`, RRF fusion) theo ADR-0001/0002. Hệ thống là **Q&A song ngữ** (VI + EN): documents và queries có thể là tiếng Việt, tiếng Anh, hoặc mixed. Ingestion đã embed sparse; query path hiện khởi tạo `EmbeddingService` với `_sparse_model=None` tại `retrieval.py` và `chatbot.py`, khiến prefetch sparse rỗng. Contextualize prompt hiện VI-biased và có thể rewrite follow-up sang ngôn ngữ khác với user intent; grade-retry cập nhật `active_query` nhưng `_retrieval` ưu tiên `contextualized_query`.

ADRs in-force liên quan: 0002 (pipeline order), 0003 (over-fetch), 0004 (normalized_score + is_fallback), 0005 (BGE reranker), 0006 (RAG orchestration).

## Goals / Non-Goals

**Goals:**

- Đối xứng sparse/dense giữa ingest và query (factory singleton).
- Chuẩn hóa text VI trước embed ở query và ingest; EN path chỉ NFC + whitespace (không regression); re-ingest corpus.
- Giữ ngôn ngữ query qua contextualize/rewrite (`vi`/`en`/`mixed`); grade-retry dùng `rewritten_query`.
- Cải thiện grade gating cho đa ngôn ngữ (raw rerank score, threshold theo `language`).
- Heuristic typo/ambiguous: mở rộng VI **bổ sung** EN markers hiện có.
- Stream error UX rõ ràng hơn (backend code + client copy locale-aware VI + EN).

**Non-Goals:**

- Thay embedding model hoặc kích thước vector (768d cố định).
- Thêm word segmenter tiếng Việt chuyên dụng (Underthesea, v.v.) trong v1.
- Thay đổi schema PostgreSQL/Qdrant payload index (kể cả field `content_search` mới — embed-time only).
- Dịch tự động corpus hoặc query (hệ thống hỗ trợ VI + EN song song, không chuyển đổi ngôn ngữ mặc định).
- Sửa toàn bộ ingestion resilience (ADR-0009) ngoài hook normalize text.
- Thêm Qdrant payload field mới (health check expose `sparse_embedding_model` là response field, không phải payload index).

## Decisions

### D1 — Shared `embedding_factory` với lazy singleton sparse model

- **Chọn:** `server/app/services/embedding_factory.py` — `get_sparse_model()` load `SparseTextEmbedding(SPARSE_EMBEDDING_MODEL)` một lần/process; `build_embedding_service()` dùng chung cho retrieval router, chatbot router, và có thể ingestion task.
- **Thay thế đã xem xét:**
  - Load sparse per-request: loại vì latency và memory churn.
  - Chỉ dense, bỏ sparse ở ingest: loại vì mất keyword leg đã index.
- **Config:** `SPARSE_EMBEDDING_MODEL: str = "Qdrant/bm25"` trong `settings`.

### D2 — Chuẩn hóa text tiếng Việt (query + ingest) — CLOSED

- **Chọn:** `server/app/helpers/text_normalize.py`:
  - `normalize_unicode(text)` → NFC.
  - `normalize_for_dense(text)` → NFC + collapse whitespace. **Diacritics preserved.**
  - `normalize_for_sparse(text)` → fold Vietnamese diacritics (ASCII folding) trên bản NFC.
- **Ingest:** Dense và sparse embed inputs PHẢI được tính độc lập (`dense_inputs = [normalize_for_dense(t)]`, `sparse_inputs = [normalize_for_sparse(t)]`) — **không dùng chung một `texts[]`**. Payload `content` giữ bản gốc; `content_hash` tính từ bản gốc (không phải bản normalized).
- **Open question đã đóng:** Không thêm field `content_search` trong Qdrant payload — embed-time normalization đã đủ; thêm field là vi phạm non-goal "no new Qdrant payload index".
- **Query:** `RetrievalService.search()` normalize trước `embed_dense` / `embed_sparse` theo cùng asymmetric scheme. **Reranker nhận `normalize_for_dense(Q)`** — không dùng sparse-folded form, vì reranker so sánh với `content` gốc có dấu.
- **Truncation:** NFC normalization PHẢI chạy TRƯỚC khi truncate theo `EMBEDDING_MAX_CHARS`; truncate từ đuôi (tail).
- **Re-ingest:** bắt buộc sau deploy; không migration SQL.

### D3 — Contextualize giữ ngôn ngữ

- **Chọn:** Cập nhật `CHATBOT_CONTEXTUALIZE_PROMPT` — reframe từ "Vietnamese enterprise Q&A" sang bilingual enterprise Q&A; rule: output MUST use the same primary language as the latest user query (`vi`, `en`, or `mixed` giữ nguyên tỷ lệ). Chỉ resolve đại từ follow-up, không dịch sang ngôn ngữ khác trừ khi history và query mixed-language cần thống nhất một ngôn ngữ (ghi rõ trong prompt).
- **Test:** follow-up `"còn cái kia thì sao?"` → standalone tiếng Việt; follow-up `"what about that one?"` → standalone tiếng Anh.

### D4 — Grade-retry query resolution

- **Chọn:** `_retrieval` resolve query theo thứ tự:
  1. `rewritten_query` (non-empty, sau grade-retry)
  2. `contextualized_query`
  3. `active_query` / `current_query`
- `contextualized_query` và `original_query` immutable cho audit (ADR-0006, rag-chat spec). `_retrieval` MUST NOT write resolved query back to `current_query`; dùng `answer_metadata["retrieval_query_used"]` nếu cần audit.
- **Fallback rewrite** khi LLM lỗi: append suffix cùng ngôn ngữ (`vi` → `chính sách hiện hành`; `en` → `relevant policy current version`).
- **Canonical implementation path:** Grade-retry rewrite behavior được định nghĩa tại `ChatbotFlowBuilder._rewrite` trong `chatbot_flow.py`. `langgraph_flow.rewrite_query_node` là legacy stub và MUST NOT diverge trong behavior — nên delegate sang shared helper hoặc được deprecated. Đây là implementation concern; rag-chat spec chỉ bắt behavior, không bắt class/method name.

### D5 — Grade confidence đa ngôn ngữ

- **Chọn:** Khi `is_fallback=False` và `rerank_score` có giá trị, grade dùng **raw rerank score** so với threshold; `normalized_score` chỉ khi reranker fail hoặc `RETRIEVAL_RERANKER=none`.
- **Threshold:** `CONFIDENCE_THRESHOLD_VI` (default `0.50`) khi `state["language"] == "vi"`; giữ `CONFIDENCE_THRESHOLD` / `CONFIDENCE_THRESHOLD_FALLBACK` cho các ngôn ngữ khác.
- **Hạ** `CONFIDENCE_THRESHOLD_FALLBACK` từ `0.70` → `0.60` (config) — ghi trong ADR-0012, không sửa ADR-0004.
- **Log:** `answer_metadata.score_source`, `raw_top_score`, `normalized_top_score`.

### D6 — Heuristic tiếng Việt

**Hai danh sách tách biệt với hai mục đích khác nhau — KHÔNG được merge:**

- **`VI_NOISE_MARKERS`** (mở rộng `REWRITE_MARKERS` hiện có): dùng cho contextualize skip heuristic — quyết định xem thread mới có cần LLM cleaning không. Mục đích: phát hiện noise/typo VI để trigger contextualize.
- **`VI_AMBIGUOUS_MARKERS`**: dùng cho fallback router heuristic — quyết định route sang `clarify`. Mục đích: phát hiện câu thiếu ngữ nghĩa độc lập.

Normative values (lowercase, no diacritics):
- `VI_NOISE_MARKERS` additions: `chinh sach`, `nghi phep`, `bao hiem`, `hop dong`, `quy dinh`, `nhan vien`, `luong`, `phep`
- `VI_AMBIGUOUS_MARKERS`: `cai nay`, `cai kia`, `the con`, `con cai`, `cai do`

**Residual gap (accepted):** Marker list VI có 8 entries — không đủ bao quát toàn bộ traffic tiếng Việt không dấu. Grade language resolution bù đắp bằng Unicode diacritic heuristic (D8). Log `language_resolution_method` để mở rộng list sau deploy.

### D7 — Stream partial_success

- Backend: map exception → `error.code` (`LLM_STREAM_TIMEOUT`, `LLM_QUOTA_EXHAUSTED`, `LLM_GENERATION_FAILED`). Taxonomy được spec tại rag-chat spec requirement *Stream error classification*.
- Client: locale-aware notice theo i18n key; thêm `NETWORK_INTERRUPTED` cho client-side disconnect. Giữ partial answer trong mọi trường hợp.
- SSE sequence contract: `metadata → token* → [error?] → done`. `done` luôn là event cuối; `done.status` là source of truth.

### D8 — Grade language resolution heuristic (MỚI)

Khi router LLM trả `language: unknown` (degrade path hoặc heuristic fallback):

1. Inspect query text thực sự dùng cho retrieval pass hiện tại (`rewritten_query` / `active_query` cho retry N>1; `contextualized_query` cho lần đầu).
2. Nếu có Unicode VI diacritics OR match `VI_NOISE_MARKERS` → classify `vi`, dùng `CONFIDENCE_THRESHOLD_VI`.
3. Nếu không → `unknown`, dùng `CONFIDENCE_THRESHOLD`.

Log `answer_metadata["language_resolution_method"]` = `router` | `heuristic` | `default` để đo false-negative rate sau deploy.

## Risks / Trade-offs

- [Re-ingest tốn thời gian/RAM Celery] → chạy maintenance window; batch theo document; monitor queue `ingestion_heavy`.
- [Fold dấu làm mất phân biệt từ đồng âm] → dense leg vẫn dùng text có dấu; sparse chỉ hỗ trợ keyword không dấu.
- [Singleton sparse model tốn RAM ~vài trăm MB] → chấp nhận; một instance per worker process.
- [Threshold VI thấp hơn → false positive] → tune qua eval; log audit để review.
- [Đổi test contextualize đổi ngôn ngữ là breaking test intent] → tests MUST assert language preservation (VI stays VI, EN stays EN), không giả định corpus một ngôn ngữ.
- [EN regression sau normalize/re-ingest] → golden recall EN + unit test `normalize_for_sparse` không đổi pure ASCII text.

## Migration Plan

1. Deploy code + config mới.
2. Verify BGE reranker health (`BGE_RERANKER_URL`).
3. Chạy re-ingest toàn bộ document `status=ready` (script hoặc maintenance task — ghi trong tasks.md).
4. Smoke test: query VI direct + VI follow-up; query EN direct + EN follow-up; stream interrupt recovery.
5. Rollback: revert deploy; corpus cũ vẫn searchable (dense unchanged); sparse index cũ vẫn valid nhưng normalize mới không áp dụng cho doc chưa re-ingest.

## Open Questions — CLOSED

- ~~Có cần `content_search` riêng trong Qdrant payload?~~ **Đã đóng:** embed-time only; thêm field vi phạm non-goal. Xem D2.
- ~~`CONFIDENCE_THRESHOLD_VI=0.50` có cần per-tenant override?~~ **Đã đóng:** v1 global settings. Có thể mở rộng per-tenant trong change riêng sau khi có eval data.
