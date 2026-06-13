# Context Bridge: Ingestion → Retrieval

> **Mục đích**: Tài liệu này là *context window* chuẩn xác để phát triển tính năng **Retrieval**. Nó tóm tắt các quyết định kỹ thuật cốt lõi của luồng **Ingestion** (đã hoàn thành, archive `2026-05-20-ingestion-feature`) mà Retrieval **bắt buộc phải tuân theo** để khớp 100% với dữ liệu đã được index.
>
> **Nguồn sự thật**: Tài liệu được rút ra từ **code thực tế đang chạy** (`server/app/...`), không chỉ từ OpenSpec. Khi OpenSpec (mức trừu tượng) và code (mức triển khai) khác nhau, mục "⚠️ Lưu ý" sẽ chỉ rõ.

---

## 0. Bức tranh tổng thể

Ingestion là một pipeline bất đồng bộ (Celery) biến file upload thành các chunk có thể tìm kiếm và trích dẫn:

```
Upload → Validate → Persist (DB) → Extract (unstructured) → Chunk (by_title + split)
       → Summarize (Gemini, cho table/image) → Embed (Dense Gemini + Sparse BM25)
       → Index (Qdrant, hybrid) → Persist citations/evidence (DB) → ready
```

**Hai kho dữ liệu, hai vai trò:**

| Kho | Vai trò | Retrieval dùng để |
| --- | --- | --- |
| **PostgreSQL (relational)** | Nguồn sự thật (authoritative): documents, permissions, jobs, citations, evidence | Re-check quyền truy cập + lấy metadata citation chính thức |
| **Qdrant (vector)** | Dữ liệu phái sinh (derived), có thể rebuild từ DB | Tìm kiếm hybrid + lọc theo role/thời gian ở tầng vector |

> **Nguyên tắc bảo mật bắt buộc** (từ design.md, mục Permission & Retrieval Rules): Retrieval phải lọc role **ở cả hai tầng** — filter trong Qdrant **VÀ** re-check quyền từ PostgreSQL trước khi trả kết quả cuối cùng. Không bao giờ trả chunk text/citation/evidence cho role không được phép.

---

## 1. Document Schema & Metadata

### 1.1 Bảng quan hệ (PostgreSQL) — nguồn sự thật

Bảng `documents` thực tế (`server/app/model/document.py`):

| Cột | Kiểu | Ghi chú |
| --- | --- | --- |
| `id` | UUID (PK) | |
| `user_id` | UUID FK → `users.id` | chủ sở hữu (code dùng `user_id`, không phải `owner_id`/`uploaded_by` như spec) |
| `filename` | String | |
| `file_url` | String | tham chiếu storage (Cloudflare R2). Spec gọi là `storage_path` |
| `file_hash` | String, indexed | dùng cho dedupe; unique khi `deleted_at IS NULL` |
| `mime_type` | String | |
| `file_size_bytes` | Integer | |
| `effective_date` | DateTime(tz) | **quan trọng cho retrieval** (xem §3.3) |
| `status` | String | `pending` / `processing` / `ready` / `failed` |
| `error_message` | Text | code gộp lỗi vào 1 cột (spec tách `failure_code`/`failure_message`) |
| `deleted_at` | DateTime(tz) | soft-delete |
| `created_at`, `updated_at` | DateTime(tz) | |

Bảng liên quan: `document_permissions` (role được phép, nguồn sự thật cho ACL), `ingestion_jobs`, `document_citations`, `document_evidence`.

**Citations** (`document_citations`): `document_id`, `chunk_id`, `block_id`, `page_number`, `source_type`, `snippet`, `created_at`.
**Evidence** (`document_evidence`): như trên + `source_hash` (bắt buộc).

> ⚠️ **Lưu ý divergence (spec vs code)**: tên cột thực tế là `user_id`, `file_url`, `file_size_bytes`, `error_message` — **không** phải `owner_id`/`uploaded_by`/`storage_path`/`failure_code` như mô tả trong `design.md`. Khi viết query Retrieval, **dùng tên cột theo code/model**.

### 1.2 Payload metadata trong Qdrant — cấu trúc Retrieval đọc trực tiếp

Mỗi point trong Qdrant mang payload (`server/app/schemas/qdrant_schema.py` → class `Payload`). Đây là cấu trúc Retrieval sẽ nhận về trong `with_payload`:

```jsonc
{
  "citation": {
    "document_id": "str",
    "document_version_id": "str",
    "page_number": 0,
    "block_id": "str",
    "snippet": "str (<=500 ký tự)",
    "source_type": "text|table|image|ocr|figure",
    "source_hash": "str|null"
  },
  "evidence": { "source_type": "...", "snippet": "...", "source_hash": "str" },
  "artifact": { "table_url": null, "image_url": null, "artifact_ref": null },

  "role_allowed": ["admin", "analyst"],   // ⬅️ FILTER BẢO MẬT
  "content": "nội dung chunk đầy đủ",     // text dùng để hiển thị/generate
  "type": "text|table|image|ocr|figure",
  "parent_id": "str",
  "order": 0,
  "chunk_id": "str",
  "file_url": "str|null",
  "source_filename": "str|null",
  "content_hash": "str|null",

  "is_active": true,                       // ⬅️ FILTER (chỉ lấy active)
  "upload_date": 1716200000,               // epoch seconds — dùng để SORT
  "effective_date": 1716200000             // epoch seconds — dùng để FILTER theo thời gian
}
```

Các field **Retrieval bắt buộc dùng để lọc/sắp xếp**: `role_allowed`, `is_active`, `effective_date`, `upload_date`, `document_id`.

---

## 2. Embedding Model & Tham số Vector

Hệ thống dùng **HYBRID embedding** (dense + sparse). Đây là điểm tối quan trọng: query trong Retrieval **phải được embed bằng đúng model và tham số này**, nếu không kết quả sẽ vô nghĩa.

### 2.1 Dense (semantic)

| Thuộc tính | Giá trị | Nguồn |
| --- | --- | --- |
| Provider | **Google Gemini** | `gemini_client.py`, `embedding_service.py` |
| Model | `gemini-embedding-2` | `config.py` → `GEMINI_EMBEDDING_MODEL` |
| **Số chiều (dimensions)** | **768** | `config.py` → `GEMINI_EMBEDDING_OUTPUT_DIMENSIONALITY` |
| API | `batchEmbedContents` (REST) | `gemini_batch_embed_texts()` |
| Tham số request | `output_dimensionality: 768`, 1 text = 1 entry | `build_text_embed_request()` |

> ⚠️ **Divergence**: `embedding_service.py` import `OpenAI` nhưng dense embedding **thực tế gọi Gemini** (`gemini_batch_embed_texts`). Bỏ qua OpenAI; sự thật là **Gemini `gemini-embedding-2`, 768 chiều**.

### 2.2 Sparse (keyword / lexical)

| Thuộc tính | Giá trị | Nguồn |
| --- | --- | --- |
| Thư viện | `fastembed` | `ingestion_tasks.py`, `embedding_service.py` |
| Model | **`Qdrant/bm25`** (`SparseTextEmbedding`) | `_build_ingestion_service()` |
| Output | `indices: list[int]`, `values: list[float]` | `SparseVector` |

> **Hệ quả cho Retrieval**: khi nhận query, phải tạo **cả hai** vector:
> 1. Dense: gọi Gemini `gemini-embedding-2` (768d) cho text query.
> 2. Sparse: gọi `SparseTextEmbedding("Qdrant/bm25").embed([query])` để lấy `indices`/`values`.
> Có thể tái sử dụng trực tiếp `EmbeddingService.embed_dense()` và `embed_sparse()` đã có sẵn.

---

## 3. Vector Database (Qdrant)

### 3.1 Kết nối & collection

| Thuộc tính | Giá trị | Nguồn |
| --- | --- | --- |
| Engine | **Qdrant** (REST API, không dùng client SDK — gọi `requests` trực tiếp) | `core/qdrant_api.py` |
| Host | `QDRANT_HOST` (mặc định `http://localhost:6333`) | `config.py` |
| Collection | `QDRANT_COLLECTION` (mặc định `SmartCorpe`) | `config.py` |

### 3.2 Cấu hình vector của collection

```jsonc
// QdrantAPI.create_collection()
{
  "vectors":        { "dense":  { "size": 768, "distance": "Cosine" } },  // named vector "dense"
  "sparse_vectors": { "sparse": {} }                                       // named vector "sparse"
}
```

→ Đây là collection **named-vectors**: dense tên `"dense"`, sparse tên `"sparse"`. Query của Retrieval phải tham chiếu đúng tên (`using: "dense"` / `using: "sparse"`).

### 3.3 Hybrid search ĐÃ được triển khai sẵn

Retrieval **không cần xây từ đầu** — đã có `QdrantService.hybrid_search()` và `QdrantAPI.hybrid_search()`. Cơ chế:

- **Prefetch song song**: nhánh sparse (limit mặc định 20) + nhánh dense (limit mặc định 20).
- **Fusion**: **RRF** (Reciprocal Rank Fusion) — `{"query": {"fusion": "rrf"}}`.
- **Sort**: theo `upload_date` giảm dần (ưu tiên tài liệu mới).
- **Limit cuối**: mặc định 10.
- **Filter `must` luôn áp dụng**:
  1. `is_active == true`
  2. `effective_date <= now()` (epoch seconds) → tài liệu chưa tới hiệu lực bị loại.
  3. `role_allowed match any [<roles của user>]` (chỉ khi truyền `role_allowed`).

Chữ ký sẵn dùng (`server/app/services/qdrant_service.py`):

```python
hybrid_search(
    dense_vector: list[float],      # 768 chiều, từ Gemini
    sparse_indices: list[int],      # từ BM25
    sparse_values: list[float],
    dense_limit: int = 20,
    sparse_limit: int = 20,
    limit: int = 10,
    role_allowed: Optional[list[str]] = None,  # ⬅️ TRUYỀN role của user
)
```

> **Việc Retrieval cần làm**: (a) embed query → dense+sparse; (b) lấy `role_allowed` của user hiện tại; (c) gọi `hybrid_search`; (d) **re-check quyền + lấy citation chính thức từ PostgreSQL** trước khi trả; (e) map payload → response (dùng `content`, `citation`, `evidence`, `file_url`).

---

## 4. Chunking Strategy

Pipeline chunk gồm **2 tầng** (`server/app/services/chunking_service.py`), với LLM summarization xen giữa.

### 4.1 Extraction
- Thư viện: **`unstructured`** → `partition_pdf`.
- Strategy: `hi_res` nếu bật trích bảng (`INGESTION_ENABLE_TABLE_EXTRACTION=true`, mặc định bật), ngược lại `fast`.
- OCR ảnh bật khi `INGESTION_ENABLE_OCR=true` (mặc định bật).
- Mỗi element được nối thêm delimiter `<<SPLIT>>` vào cuối text.

### 4.2 Tầng 1 — Chunk theo tiêu đề (`chunk_by_title`)
- `max_characters = 3000`
- `new_after_n_chars = 2400` (ngưỡng mềm để mở chunk mới)
- `combine_text_under_n_chars = 500` (gộp các đoạn quá ngắn)
- Loại bỏ element: `FigureCaption`, `PageBreak`, `Footer`, `Header`.

### 4.3 Summarization (chỉ cho table/figure)
- Chunk chứa table/image và đủ dài (`>= INGESTION_TABLE_SUMMARY_MIN_TEXT_CHARS`, mặc định 200) → sinh "searchable description" bằng **Gemini** (`gemini-3.1-flash-lite`), giới hạn số lần gọi (`INGESTION_TABLE_SUMMARY_MAX_CALLS=6`, batch 3).
- Chunk text thường giữ nguyên nội dung.

### 4.4 Tầng 2 — Split nhỏ (`_split_chunk` / `_get_small_chunks`)
- Tách lại theo delimiter `<<SPLIT>>`.
- **Merge đoạn ngắn**: đoạn `< min_element_length (=100 ký tự)` được nối vào đoạn trước.
- Gán quan hệ phân cấp: `parent_id` (UUID), `order` tăng dần, `chunk_id = "{parent_id}:{order}"`.
- Phần tử đầu của nhóm dùng làm `title`.

### 4.5 Giới hạn an toàn
- `INGESTION_MAX_PAGE_COUNT = 200`
- `INGESTION_MAX_CHUNK_COUNT = 4000`
- Batch embed/upsert: `INGESTION_EMBED_BATCH_SIZE = 64`, `INGESTION_UPSERT_BATCH_SIZE = 64`.

> **Hệ quả cho Retrieval**: chunk có 2 cấp (`parent_id` ↔ `chunk_id`). Khi hiển thị kết quả, có thể dùng `parent_id`/`order` để gom hoặc mở rộng ngữ cảnh xung quanh một hit. `block_id` (`{document_id}:{page}:{index}:{corr}`) liên kết chunk vector ↔ citation/evidence trong DB.

---

## 5. Checklist khởi tạo cho AI code Retrieval

1. **Embed query đúng chuẩn**: dense = Gemini `gemini-embedding-2` (768d, Cosine); sparse = `Qdrant/bm25`. Tái dùng `EmbeddingService`.
2. **Gọi hybrid search có sẵn**: `QdrantService.hybrid_search(...)` với RRF fusion; luôn truyền `role_allowed`.
3. **Tôn trọng filter mặc định**: `is_active`, `effective_date <= now`, `role_allowed` — đã có trong `QdrantAPI`.
4. **Double-check bảo mật**: sau khi nhận kết quả Qdrant, re-check quyền từ `document_permissions` (PostgreSQL) trước khi trả.
5. **Citation chính thức lấy từ DB**: dùng `QdrantService.get_document_citations()` / `get_document_evidence()` thay vì chỉ tin payload, để tránh payload cũ.
6. **Map field đúng tên model**: `user_id`, `file_url`, `file_size_bytes`, `error_message` (không phải tên trong spec).
7. **Trả về cho LLM answer**: dùng `payload.content` làm context, `payload.citation`/`evidence` làm dẫn chứng; model chat là `gemini-3.5-flash` (`GEMINI_CHAT_MODEL`).

---

## 6. Tham chiếu file gốc

| Chủ đề | File |
| --- | --- |
| Hợp đồng/spec gốc | `openspec/changes/archive/2026-05-20-ingestion-feature/{proposal,design,tasks}.md` |
| Orchestration pipeline (Celery) | `server/app/tasks/ingestion_tasks.py` |
| Điều phối extract→chunk→embed→index | `server/app/services/ingestion_service.py` |
| Chunking (unstructured, by_title, split) | `server/app/services/chunking_service.py` |
| Embedding (dense Gemini + sparse BM25) | `server/app/services/embedding_service.py`, `server/app/services/gemini_client.py` |
| Qdrant (collection, hybrid search, payload) | `server/app/services/qdrant_service.py`, `server/app/core/qdrant_api.py` |
| Schema payload/point/citation/evidence | `server/app/schemas/qdrant_schema.py` |
| Cấu hình & tham số | `server/app/core/config.py` |
| Model `documents` | `server/app/model/document.py` |
