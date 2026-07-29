# Workflow Chatbot SmartCope

> **Mục đích**: Mô tả luồng xử lý end-to-end của chatbot RAG — từ request HTTP đến câu trả lời có trích dẫn — với trọng tâm vào `RetrievalService` (`server/app/core/retrieval.py`) và các node LangGraph.
>
> **Nguồn code chính**: `server/app/routers/chatbot.py`, `server/app/core/chatbot_flow.py`, `server/app/core/langgraph_flow.py`, `server/app/core/retrieval.py`

---

## 1. Tổng quan kiến trúc

SmartCope chatbot là hệ thống **agentic RAG** (Retrieval-Augmented Generation):

1. Người dùng gửi câu hỏi qua `POST /chatbot/ask`.
2. **LangGraph** điều phối các bước: chuẩn hóa câu hỏi → phân loại intent → truy vấn tài liệu → đánh giá chất lượng → sinh câu trả lời hoặc fallback.
3. **`RetrievalService.search()`** thực hiện hybrid search (dense + sparse/BM25) trên Qdrant, kèm kiểm tra quyền PostgreSQL và rerank.
4. LLM (Gemini) sinh câu trả lời dựa trên context đã lọc, kèm citation snapshot lưu vào DB.

```mermaid
flowchart TD
    START([POST /chatbot/ask]) --> LOAD[Load history + persist user message]
    LOAD --> AUTH[auth_context_loader]
    AUTH --> CTX[contextualize_query]
    CTX --> ROUTER[intent_router]
    ROUTER -->|clarify| CLARIFY[clarify_query]
    ROUTER -->|info_query| RET[retrieval]
    ROUTER -->|fallback| FB[fallback_answer]
    CLARIFY --> END1([END — trả câu hỏi làm rõ])
    RET --> RERANK[rerank]
    RERANK --> GRADE[grade]
    GRADE -->|đủ tin cậy| ANSWER[answer]
    GRADE -->|điểm thấp| REWRITE[rewrite_query]
    GRADE -->|không có doc| FB
    REWRITE -->|retry ≤ 3| RET
    REWRITE -->|hết budget| FB
    ANSWER --> END2([END — success / partial_success])
    FB --> END3([END — abstain])
```

---

## 2. Điểm vào API

**File**: `server/app/routers/chatbot.py`

| Bước | Mô tả |
|------|--------|
| Xác thực | `get_current_user` — JWT, lấy `User` hiện tại |
| Thread | Resolve hoặc tạo `thread_id`; load `history_turns` **trước** khi lưu message user (để contextualize không thấy turn hiện tại) |
| Persist user | Ghi message user vào PostgreSQL (`messages`) |
| Khởi tạo state | `init_chat_state()` + `RetrievalContract` từ `ChatbotContractService` |
| Chạy graph | `ChatbotFlowBuilder(...).build().invoke(state)` |
| Persist assistant | Lưu câu trả lời + `message_citations` (snapshot) trong cùng transaction |

**Ba lớp query** (audit log, không expose hết ra client):

| Trường state | Ý nghĩa |
|--------------|---------|
| `original_query` | Câu hỏi gốc từ client, **bất biến** |
| `contextualized_query` | Câu hỏi độc lập sau contextualize (dùng cho router, retrieval, answer) |
| `rewritten_query` | Chỉ ghi bởi node rewrite khi grade thất bại; dùng cho retry retrieval |

---

## 3. Vai trò từng node LangGraph

Graph được build trong `ChatbotFlowBuilder` (`server/app/core/chatbot_flow.py`). Định nghĩa state và node stub nằm ở `server/app/core/langgraph_flow.py`.

### 3.1 `auth_context_loader`

| | |
|---|---|
| **File triển khai** | `chatbot_flow.py` → `_auth_context_loader` |
| **Vai trò** | Khởi tạo metadata cho turn: đặt `active_query`, gắn `answer_prompt` vào `answer_metadata` |
| **Input** | `current_query`, `retrieval_contract` (đã có từ `init_chat_state`) |
| **Output** | `status = "auth_context_loaded"` |
| **Chuyển tiếp** | Luôn → `contextualize_query` |

> Contract phân quyền (`allowed_document_ids`, role, `now_utc`) đã được resolve khi khởi tạo state; node này không gọi DB thêm.

---

### 3.2 `contextualize_query`

| | |
|---|---|
| **File triển khai** | `langgraph_flow.py` → `contextualize_query_node` |
| **Vai trò** | Viết lại câu hỏi thành câu **độc lập** (standalone) dựa trên lịch sử hội thoại; sửa typo/noise |
| **Skip** | Không có history **và** không có noise marker (`REWRITE_MARKERS`) → `contextualized_query = original_query` |
| **Degrade** | LLM timeout/lỗi → fallback về `original_query`, flag `contextualize_degraded = true` (không 503) |
| **Chuyển tiếp** | Luôn → `intent_router` |

---

### 3.3 `intent_router`

| | |
|---|---|
| **File triển khai** | `langgraph_flow.py` → `router_node` |
| **Vai trò** | Phân loại intent bằng LLM (JSON): `CLARIFY`, `RETRIEVE`, `FALLBACK` |
| **Input query** | `contextualized_query` (không dùng raw follow-up) |
| **Routing** | |

| Quyết định | `node_state` | Route tiếp |
|------------|--------------|------------|
| Câu hỏi mơ hồ | `clarify_query` | → clarify |
| Câu hỏi thông tin | `retrieval` | → retrieval |
| Confidence < 0.2 hoặc FALLBACK | `fallback_answer` | → fallback |
| Query rỗng | `fallback_answer` | → fallback |

> Action `REWRITE` ở router đã deprecated; typo được xử lý ở contextualize.

---

### 3.4 `clarify_query`

| | |
|---|---|
| **File triển khai** | `langgraph_flow.py` → `clarify_query_node` |
| **Vai trò** | Sinh **một câu hỏi làm rõ** (LLM hoặc template mặc định) thay vì retrieve sớm |
| **Output** | `answer` = câu hỏi clarify, `status = "clarification_generated"` |
| **Chuyển tiếp** | → **END** (API trả `status: "clarify"`, không citation) |

---

### 3.5 `retrieval` ⭐

| | |
|---|---|
| **File triển khai** | `chatbot_flow.py` → `_retrieval` |
| **Core service** | `RetrievalService.search()` trong `server/app/core/retrieval.py` |
| **Vai trò** | Gọi hybrid retrieval với query = `contextualized_query` (hoặc `rewritten_query` qua `active_query` sau rewrite) |
| **Output state** | `selected_chunks`, `clean_context`, `retrieval_contract`, `resolution_reason` |
| **Early exit** | Không quyền / không chunk / context rỗng → set `fallback_reason`, **không** chuyển fallback ngay (grade xử lý sau) |
| **Chuyển tiếp** | Luôn → `rerank` |

Chi tiết pipeline `RetrievalService` — xem **Mục 4**.

---

### 3.6 `rerank`

| | |
|---|---|
| **File triển khai** | `chatbot_flow.py` → `_rerank` |
| **Vai trò** | Sắp xếp lại `selected_chunks` theo `normalized_score` (giảm dần) |
| **Ghi chú** | Rerank thực sự (BGE/Cohere) đã chạy **bên trong** `RetrievalService._rerank_documents`; node graph này là bước ordering/consistency trước grade |
| **Chuyển tiếp** | Luôn → `grade` |

---

### 3.7 `grade`

| | |
|---|---|
| **File triển khai** | `chatbot_flow.py` → `_grade` |
| **Vai trò** | Đánh giá context có đủ tin cậy để trả lời không |
| **Logic** | Lấy top chunk → so `normalized_score` với ngưỡng: |
| | • Bình thường: `CONFIDENCE_THRESHOLD` (mặc định 0.55) |
| | • Reranker fallback: `CONFIDENCE_THRESHOLD_FALLBACK` (mặc định 0.70) |
| **Output** | `grade = "yes"` hoặc `"no"`, `clean_context` = text ghép từ chunks (có token budget) |
| **Routing** | |

| Điều kiện | Đích |
|-----------|------|
| `grade == "yes"` | → `answer` |
| Không doc / không context | → `fallback_answer` |
| `retry_count >= 3` | → `fallback_answer` |
| Điểm thấp, còn retry | → `rewrite_query` |

---

### 3.8 `rewrite_query`

| | |
|---|---|
| **File triển khai** | `chatbot_flow.py` → `_rewrite` |
| **Vai trò** | LLM viết lại query để cải thiện recall khi grade thất bại |
| **Giới hạn** | Tối đa **3 lần** retry (`retry_count > 3` → fallback) |
| **Immutability** | Chỉ ghi `rewritten_query` + `active_query`; **không** ghi đè `original_query` / `contextualized_query` |
| **Chuyển tiếp** | → `retrieval` (vòng lặp) hoặc → `fallback_answer` |

---

### 3.9 `answer`

| | |
|---|---|
| **File triển khai** | `chatbot_flow.py` → `_answer` |
| **Vai trò** | Xây citations, gọi Gemini sinh câu trả lời grounded trên context |
| **Citations** | Top 5 chunk → `message_citations` snapshot (document_id, chunk_id, page, snippet, block_id…) |
| **Streaming** | Nếu `stream=true`: build `stream_prompt`, defer generation sang SSE (`_stream_answer`) |
| **Lỗi LLM** | `partial_success` — retrieval OK nhưng generation fail |
| **Chuyển tiếp** | → **END** |

---

### 3.10 `fallback_answer`

| | |
|---|---|
| **File triển khai** | `chatbot_flow.py` → `_fallback` |
| **Vai trò** | **Abstain** — không bịa câu trả lời khi thiếu context hoặc tin cậy thấp |
| **Output** | `abstain=true`, `clarification_prompt` gợi ý user cung cấp thêm từ khóa |
| **Chuyển tiếp** | → **END** (`status: "abstain"`) |

---

### 3.11 Node không dùng trong graph hiện tại

| Node | Ghi chú |
|------|---------|
| `tool_use` | Định nghĩa trong `LangGraphPlan` cho action query; **chưa** wired vào `ChatbotFlowBuilder` |
| `save_turn` | Persistence do router API xử lý sau `invoke`, không phải node graph |

---

## 4. Pipeline `RetrievalService.search()` — chi tiết

**File**: `server/app/core/retrieval.py`  
**ADR**: [0002](../adr/0002-retrieval-pipeline-order.md) (thứ tự pipeline), [0003](../adr/0003-overfetch-strategy.md), [0004](../adr/0004-normalized-score-contract.md), [0005](../adr/0005-pluggable-reranker.md)

```mermaid
flowchart LR
    A[Resolve RetrievalContract] --> B{allowed_document_ids?}
    B -->|Không| Z[Trả rỗng — no_authorized_documents]
    B -->|Có| C[Embed dense + sparse]
    C --> D[Qdrant hybrid_search<br/>over-fetch × OVERFETCH_MULTIPLIER]
    D --> E[Lọc temporal validity]
    E --> F[PostgreSQL batch authorization]
    F --> G[Deduplicate versions]
    G --> H[Rerank top RERANK_K]
    H --> I[VersionResolver — chọn bản mới nhất]
    I --> J[Enrich citation/evidence từ PG/Qdrant]
    J --> K[RetrievalResult]
```

### 4.1 Bước 1 — Retrieval contract

```python
contract = ChatbotContractService.resolve_retrieval_contract(db, user)
```

Contract đảm bảo user chỉ truy cập document thỏa:

1. **Permission**: membership trực tiếp hoặc `document_permissions` theo role
2. **Lifecycle**: `status == 'ready'`, `deleted_at IS NULL`
3. **Effective date**: `effective_date IS NULL` hoặc `<= now_utc`

Nếu `allowed_document_ids` rỗng → trả ngay `resolution_reason = "no_authorized_documents"`.

### 4.2 Bước 2 — Embedding query

- **Dense**: Gemini embedding (`embed_dense`) — vector 768 chiều
- **Sparse**: BM25 sparse vector (`embed_sparse`) — indices + values cho hybrid search

Lỗi embedding → `RetrievalDependencyError(code="EMBEDDING_ERROR")`.

### 4.3 Bước 3 — Qdrant hybrid search

```python
qdrant_limit = top_k * OVERFETCH_MULTIPLIER  # mặc định over-fetch 3×
qdrant_service.hybrid_search(
    dense_vector, sparse_indices, sparse_values,
    limit=qdrant_limit,
    role_allowed=user_roles,
    document_ids=allowed_document_ids,  # allowlist push-down
)
```

- Filter `document_id` theo allowlist **trước** khi search (ADR-0002)
- Filter `role_allowed` ở payload Qdrant (tối ưu, không thay PG)

### 4.4 Bước 4 — Lọc temporal

`VersionResolver.is_temporally_valid(doc, now_utc)` — loại chunk có `effective_date` tương lai hoặc `is_active=false`.

### 4.5 Bước 5 — PostgreSQL batch re-check

`_apply_pg_batch_authorization()` — **chốt chặn bảo mật cuối** trước rerank:

- Document tồn tại, trong allowlist, `ready`, chưa xóa, effective date hợp lệ
- Nếu có `role_id`: join `document_permissions`

Ghi audit `pg_deny_count` cho chunk bị loại.

### 4.6 Bước 6 — Deduplicate & rerank

1. `VersionResolver.deduplicate_documents()` — gom phiên bản trùng
2. `_rerank_documents()` — rerank top `RERANK_K` bằng BGE (hoặc `RETRIEVAL_RERANKER=none`)
3. Normalize score: min-max (thành công) hoặc rank-based (reranker lỗi → `is_fallback=true`)

### 4.7 Bước 7 — Version resolution & enrich

- `VersionResolver.resolve_latest_documents()` → `clean_context`, `selected_version_key`
- `_enrich_chunks_with_pg_metadata()` — citation, evidence, `source_title` từ filename
- `_to_raw_chunk_response()` — format API với `normalized_score`, `is_fallback`

### 4.8 `RetrievalResult` — cấu trúc trả về

| Trường | Ý nghĩa |
|--------|---------|
| `contract` | RetrievalContract đã dùng |
| `selected_chunks` | Top-k chunk cho LLM (đã normalize score) |
| `clean_context` | Context text sau version resolution |
| `resolution_reason` | Lý do chọn cluster phiên bản |
| `version_resolution` | Metadata cluster phiên bản |

---

## 5. Luồng dữ liệu `ChatState` (tóm tắt)

| Giai đoạn | Trường state quan trọng |
|-----------|-------------------------|
| Sau auth | `retrieval_contract`, `original_query`, `allowed_document_ids` |
| Sau contextualize | `contextualized_query`, `active_query` |
| Sau router | `route`, `intent`, `node_state`, `language` |
| Sau retrieval | `selected_chunks`, `clean_context`, `retrieved_docs` |
| Sau grade | `grade`, `clean_context` (đã build token budget) |
| Sau rewrite | `rewritten_query`, `retry_count`, `active_query` |
| Sau answer | `answer`, `citations`, `stream_prompt` (nếu stream) |
| Fallback | `abstain`, `abstain_reason`, `clarification_prompt` |

---

## 6. Cấu hình môi trường liên quan

| Biến | Vai trò |
|------|---------|
| `OVERFETCH_MULTIPLIER` | Hệ số over-fetch Qdrant (mặc định 3) |
| `RERANK_K` | Số candidate đưa vào reranker |
| `RETRIEVAL_RERANKER` | `bge` hoặc `none` |
| `CONFIDENCE_THRESHOLD` | Ngưỡng grade khi rerank OK |
| `CONFIDENCE_THRESHOLD_FALLBACK` | Ngưỡng cao hơn khi reranker fallback |
| `MAX_CONTEXT_TOKENS` | Token budget khi ghép context cho LLM |
| `CONVERSATION_HISTORY_TURNS` | Số turn history cho contextualize |
| `CONTEXTUALIZE_TIMEOUT_MS` | Timeout contextualize LLM |
| `GEMINI_CHAT_MODEL` / `GEMINI_GENERATE_MODEL` | Model sinh câu trả lời / phụ trợ |

---

## 7. Audit & observability

| Log event | Nơi phát |
|-----------|----------|
| `retrieval_audit` | `RetrievalService._log_retrieval_audit` — query, chunk_ids, latency, status |
| `retrieval_pg_recheck` | Sau PG batch auth |
| `retrieval_stage_counts` | Debug counts qua từng stage |
| `chat_audit` | Router API — original/contextualized/rewritten query, citations, latency |

---

---

## 7.1 Streaming path (`stream=true`)

Khi client gửi `stream: true`, API mở SSE **ngay** sau khi lưu user message (không chờ `invoke` xong).

| Bước | Mô tả |
|------|--------|
| Early response | `StreamingResponse` + `SessionLocal()` riêng cho graph |
| Graph | `flow.stream(state, stream_mode="updates")` — emit `phase` sau mỗi node |
| Answer | `metadata` → `phase: generate` → `token*` → `error?` → `done` |
| Clarify / abstain | `done` với `status` tương ứng (không trả JSON muộn) |

**Phase ids** (SSE `event: phase`): `contextualize`, `route`, `retrieve`, `rerank`, `grade`, `rewrite`, `clarify`, `fallback`, `generate`.

**Client**: parse `phase` → hiển thị i18n; `metadata` → citations sớm; `token` → append answer.

---

## 8. Sơ đồ tuần tự (happy path, stream=true)

```mermaid
sequenceDiagram
    participant U as User
    participant API as chatbot.py
    participant G as LangGraph
    participant R as RetrievalService
    participant Q as Qdrant
    participant PG as PostgreSQL
    participant LLM as Gemini

    U->>API: POST /chatbot/ask stream=true
    API->>API: load history, persist user msg
    API-->>U: SSE opens
    API->>G: stream updates
    loop each node
        G-->>API: node complete
        API-->>U: phase
    end
    G->>R: search
    R->>PG: contract + auth
    R->>Q: hybrid_search
    R-->>G: chunks
    API-->>U: metadata citations
    API-->>U: phase generate
    loop tokens
        API->>LLM: streamGenerateContent
        LLM-->>API: delta
        API-->>U: token
    end
    API->>PG: persist assistant + citations
    API-->>U: done
```

### Non-stream (`stream=false`)

```mermaid
sequenceDiagram
    participant U as User
    participant API as chatbot.py
    participant G as LangGraph
    participant R as RetrievalService
    participant Q as Qdrant
    participant PG as PostgreSQL
    participant LLM as Gemini

    U->>API: POST /chatbot/ask
    API->>API: load history, persist user msg
    API->>G: invoke(state)
    G->>G: auth_context_loader
    G->>LLM: contextualize_query optional
    G->>LLM: intent_router
    G->>R: search
    R->>PG: resolve contract + batch auth
    R->>Q: hybrid_search
    R-->>G: selected_chunks
    G->>G: rerank + grade
    G->>LLM: answer grounded
    G-->>API: final state
    API->>PG: persist assistant + citations
    API-->>U: ChatResponse JSON
```

---

## 9. File tham chiếu

| File | Trách nhiệm |
|------|-------------|
| `server/app/routers/chatbot.py` | HTTP API, persistence, streaming |
| `server/app/core/chatbot_flow.py` | LangGraph builder + node triển khai thực |
| `server/app/core/langgraph_flow.py` | `ChatState`, enums, contextualize/router/clarify |
| `server/app/core/retrieval.py` | Hybrid retrieval, rerank, PG auth, enrich |
| `server/app/core/chatbot_contract.py` | `RetrievalContract` — RBAC + lifecycle |
| `server/app/core/version_resolution.py` | Chọn phiên bản document, `clean_context` |
| `server/app/services/qdrant_service.py` | Hybrid search Qdrant |
| `server/app/services/embedding_service.py` | Dense + sparse embedding |
| `server/app/services/reranker.py` | BGE reranker pluggable |

---

*Tài liệu phản ánh code tại thời điểm tạo. Khi thay đổi graph hoặc pipeline retrieval, cập nhật file này cùng ADR tương ứng.*
