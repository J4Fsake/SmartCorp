# 🏢 SmartCorp Oracle - Agentic RAG Internal Procedure System

![Python](https://img.shields.io/badge/Python-3.11-blue?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688?logo=fastapi&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-14-black?logo=next.js&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-Vector_DB-FF5252)

## 📌 1. Giới thiệu Đồ án (Overview)
SmartCorp Oracle là hệ thống hỏi đáp nội bộ ứng dụng kiến trúc lai giữa Agentic RAG, giao diện Next.js và cơ chế phân quyền bảo mật. Hệ thống tự động bóc tách dữ liệu đa định dạng, suy luận qua LLM và cung cấp hướng dẫn nghiệp vụ từng bước một cách minh bạch và chính xác.

---

## 🛠️ 2. Công nghệ sử dụng (Tech Stack)
* **Frontend:** Next.js, Vercel AI SDK (Streaming UI).
* **Backend & Agent:** FastAPI (Python), LangGraph.
* **Database:** Qdrant (Vector DB), PostgreSQL (Relational DB).
* **AI & Search:** Hybrid Search (BM25 + Semantic 1356d), Cohere/BGE-Reranker, LlamaParse/Unstructured.io.

---

## ✨ 3. Chức năng chính & Giao diện (Core Features)
<img width="1897" height="911" alt="Screenshot 2026-04-04 201901" src="https://github.com/user-attachments/assets/9fb9953c-a7e0-4a26-a416-aa5aa8c5198d" />
<img width="1906" height="903" alt="image" src="https://github.com/user-attachments/assets/72847aa9-60d0-4c5e-a6f1-799fa4aa4847" />

### 3.1. Tìm kiếm Lai Tích hợp Phân quyền (Role-based Hybrid Search)
* Kết hợp sức mạnh tìm kiếm Vector và BM25.
* Lọc kết quả ngay từ tầng Database thông qua trường `role_allowed` trong cấu trúc Payload.
* Tích hợp Reranker để đẩy các kết quả chính xác nhất lên đầu.

<img width="2048" height="1747" alt="image" src="https://github.com/user-attachments/assets/39b179cb-4605-47bc-8576-14f9b49763eb" />

### 3.2. Tác tử Điều phối & Tự sửa lỗi (Router & Self-Correction Agent)
* Router Agent tự động phân loại ý định người dùng.
* Vòng lặp Self-Correction tự động đánh giá và biến đổi câu truy vấn nếu tìm kiếm ban đầu thất bại.
* Lịch sử ngữ cảnh được duy trì liên tục qua cơ chế `thread_id` của LangGraph.


### 3.3. Minh bạch Trích dẫn (Citation UX) & Quản lý Phiên bản (Versioning)
* **Citation UX:** Hiển thị trực tiếp nội dung gốc tại Panel bên phải khi click vào nguồn trích dẫn. Dữ liệu trích dẫn (`chunk_text`) được lưu độc lập để bảo toàn lịch sử hội thoại.
* **Collision & Versioning:** Phát hiện trùng lặp file qua thuật toán băm (file hash). Qdrant sử dụng `effective_date` (Unix timestamp) để phân loại và chỉ đưa ngữ cảnh mới nhất, sạch nhất vào LLM.
<img width="1919" height="911" alt="Screenshot 2026-04-04 202134" src="https://github.com/user-attachments/assets/3d431a8a-6aa5-4623-95e0-247071e1e99f" />

---

## 🚀 4. Hướng dẫn Cài đặt & Kiểm thử (Getting Started)

### 4.1. Yêu cầu môi trường (Prerequisites)
* Docker Desktop (khuyến nghị khi onboarding team).
* Node.js 20+ và `pnpm` (nếu chạy local frontend).
* Python 3.11+ (nếu chạy local backend).
* PostgreSQL URL hợp lệ (đang dùng Neon theo `.env.docker.example`).

---

### 4.2. Cách 1 - Chạy nhanh toàn bộ bằng Docker (Khuyến nghị)
Chạy từ thư mục gốc dự án `SmartCope`.

1. Tạo file môi trường Docker:
```bash
cp .env.docker.example .env.docker
```

2. Cập nhật các biến bắt buộc trong `.env.docker` và `server/.env`:
* `DATABASE_URL`
* `JWT_ACCESS_SECRET`
* `JWT_REFRESH_SECRET`
* `GEMINI_API_KEY` (ingestion summaries + embeddings; hỗ trợ key `AIza...` hoặc `AQ....`)
* Dense embeddings dùng `gemini-embedding-2` (768 dims, cấu hình trong `server/.env` qua `GEMINI_EMBEDDING_*`). Sau khi đổi model, cần **re-ingest** tài liệu và có thể recreate Qdrant collection.
* Free-tier Gemini: embedding tự retry khi gặp RPM 429 và pacing giữa batch qua `GEMINI_EMBEDDING_MIN_INTERVAL_SECONDS` (mặc định `0.7`).
* Sau khi deploy **Vietnamese text normalization** (ADR-0011), cần **re-ingest toàn bộ document `status=ready`** để sparse/dense vectors đồng bộ với query path mới. Đặt `NORMALIZATION_DEPLOYED_AT` (ISO-8601 UTC, ví dụ `2026-07-12T10:00:00Z`) trong `server/.env` lúc deploy; API log `reingest_pending_count`, `reingest_total_ready_count`, và `reingest_completion_pct` lúc startup.
* `OPENAI_API_KEY` (nếu dùng tính năng LLM)
* Retrieval/RAG defaults:
  * `RETRIEVAL_RERANKER=none` (mặc định Docker nhẹ; dùng `bge` khi bật profile `rerank` — xem bước 3)
  * `OVERFETCH_MULTIPLIER=3`
  * `RERANK_K=30`
  * `MAX_CONTEXT_TOKENS=30000`
  * `CONFIDENCE_THRESHOLD=0.55`
  * `CONFIDENCE_THRESHOLD_FALLBACK=0.70`
  * `RERANKER_TIMEOUT_SECONDS=2.5`
  * `RERANKER_CONNECT_TIMEOUT_SECONDS=1.0`

Workers đọc `server/.env` qua Docker (`env_file` + mount). Đặt `GEMINI_API_KEY` trong `server/.env` là đủ cho ingestion.

3. Khởi động stack (mặc định — không reranker, nhẹ hơn):

```bash
docker compose --env-file .env.docker up --build
```

Lệnh trên khởi động redis, qdrant, server, workers, beat, client. **Không** khởi động reranker BGE (~3 GB RAM). Ingestion/OCR vẫn chạy qua `worker-heavy`.

Để build lại chỉ service đã đổi (nhanh hơn `--build` cả stack):

```bash
docker compose build server
docker compose build client
```

Full RAG với BGE reranker (tuỳ chọn):

```bash
# Trong .env.docker hoặc server/.env: RETRIEVAL_RERANKER=bge
docker compose --env-file .env.docker --profile rerank up --build
```

**Lưu ý:** Nếu `RETRIEVAL_RERANKER=bge` mà không bật `--profile rerank`, request retrieve/chat sẽ lỗi (BGE client raise, không auto-fallback). Giữ `RETRIEVAL_RERANKER=none` khi chạy stack mặc định.

Docker Compose khởi động các Celery workers và Beat scheduler:
- `worker-heavy` — queue `ingestion_heavy` (parse/OCR ingestion)
- `worker-maintenance` — queue `maintenance` (watchdog, GC)
- `beat` — Celery Beat; **bắt buộc** cho stale ingestion watchdog (`reconcile_stale_ingestion_jobs`, mỗi 5 phút). Nếu `beat` không chạy, tài liệu kẹt `processing` sẽ không được reconcile tự động.

**Docker dev note:** Service `server` trong Compose **không** dùng `uvicorn --reload` (tránh OOM từ watchfiles khi cold-load BM25 sparse model). Hot reload khi dev native: `uvicorn app.main:app --reload` ngoài Docker. API pre-warm sparse model lúc startup; `GET /healthz` trả `sparse_model_ready: true` khi model sẵn sàng (503 nếu warm thất bại).

4. Truy cập các endpoint sau khi container healthy:
* Client: `http://localhost:3000`
* API: `http://localhost:8000`
* API Health: `http://localhost:8000/healthz`
* Qdrant: `http://localhost:6333`

5. Dừng hệ thống:
```bash
docker compose down
```

OCR profile (tuỳ chọn):
```bash
docker compose --env-file .env.docker --profile ocr run --rm tesseract --version
```

Reranker profile (tuỳ chọn — kết hợp với `RETRIEVAL_RERANKER=bge`):
```bash
docker compose --env-file .env.docker --profile rerank up --build
```

---

### 4.3. Cách 2 - Chạy local (Backend + Frontend riêng)

#### Bước A - Chạy hạ tầng phụ trợ (Redis + Qdrant)
Từ thư mục gốc `SmartCope`:
```bash
docker compose up -d redis qdrant
```

#### Bước B - Chạy Backend (FastAPI)
Từ thư mục `server`:
```bash
cd server
source smartcope/Scripts/activate
pip install -r requirements.txt
```

Tạo file `.env` trong `server` (có thể copy từ root `.env.docker.example` rồi chỉnh lại cho local). Tối thiểu cần:
```env
DATABASE_URL=postgresql://USER:PASSWORD@YOUR-NEON-HOST/DATABASE?sslmode=require
JWT_ACCESS_SECRET=change-me-access-secret
JWT_REFRESH_SECRET=change-me-refresh-secret
QDRANT_HOST=http://localhost:6333
CORS_ORIGINS=http://localhost:3000
CELERY_BROKER_URL=redis://localhost:6379/0
CELERY_RESULT_BACKEND=redis://localhost:6379/1
ROLE_MANAGER_ALLOWLIST=admin,manager
OPENAI_API_KEY=your-openai-api-key
RETRIEVAL_RERANKER=bge
OVERFETCH_MULTIPLIER=3
RERANK_K=30
MAX_CONTEXT_TOKENS=30000
CONFIDENCE_THRESHOLD=0.55
CONFIDENCE_THRESHOLD_FALLBACK=0.70
RERANKER_TIMEOUT_SECONDS=2.5
RERANKER_CONNECT_TIMEOUT_SECONDS=1.0
```

Lưu ý: `OPENAI_API_KEY` là bắt buộc nếu bạn muốn chạy luồng ingest tài liệu (chunking/embedding).
Nếu cần giảm rủi ro khi deploy retrieval mới, đặt `RETRIEVAL_RERANKER=none` để rollback sang RRF-only.

Chạy migration và start API:
```bash
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 8001
```

Chạy worker (terminal khác, tuỳ chọn nhưng khuyến nghị khi ingest tài liệu):
```bash
cd server
source smartcope/Scripts/activate
celery -A app.core.celery_app.celery_app worker --loglevel=info -Q ingestion
```

Nếu chạy local trên Windows và gặp lỗi `PermissionError: [WinError 5] Access is denied` từ `billiard/pool`, chạy worker với pool `solo`:
```bash
cd server
source smartcope/Scripts/activate 
celery -A app.core.celery_app.celery_app worker --loglevel=info -Q ingestion -P solo --concurrency=1
```

#### Bước C - Chạy Frontend (Next.js)
Từ thư mục `client`:
```bash
cd client
pnpm install
```

Tạo `.env.local` và cấu hình API base URL:
```env
NEXT_PUBLIC_API_BASE_URL=http://localhost:8000/api
```

Start frontend:
```bash
pnpm dev
```

Mặc định frontend chạy tại `http://localhost:3000`.

---

### 4.4. Kiểm tra nhanh sau khi khởi động
```bash
curl http://localhost:8000/healthz
```

Kết quả kỳ vọng:
```json
{"status":"ok"}
```

---

### 4.5. Ingestion resilience (ops)

Các biến sau đặt trong `server/.env` (workers và API đều đọc qua `env_file`). Chi tiết kiến trúc: ADR-0009.

| Variable | Default | Purpose |
|----------|---------|---------|
| `INGESTION_OCR_LANGUAGES` | `vie,eng` | Mã ngôn ngữ Tesseract/Unstructured truyền vào `partition_pdf(languages=...)`. Mặc định song ngữ VI+EN; image Docker đã cài `tesseract-ocr-vie` + `tesseract-ocr-eng`. Đổi (ví dụ `eng`) nếu corpus chỉ tiếng Anh. Document đã OCR bằng default EN cũ cần **re-ingest** sau khi đổi. |
| `INGESTION_MAX_PAGES_PER_BATCH` | `5` | Số trang tối đa mỗi lần parse vật lý (`pypdf` subset → `partition_pdf`). Giảm peak RAM parse stage; hạ xuống `2`–`3` nếu scan `hi_res` vẫn OOM. |
| `INGESTION_HEAVY_MAX_PAGES_PER_BATCH` | `2` | Batch size khi document “nặng” (`INGESTION_HEAVY_*`) hoặc đa số trang cần OCR/`hi_res` (ADR-0013). |
| `INGESTION_ENABLE_OCR_AUTO` | `true` | Khi `true` + OCR bật → OCR theo probe từng trang; `false` → legacy luôn OCR mọi trang. |
| `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO` | `true` | Khi `true` + trích bảng bật → `hi_res` theo heuristic từng trang; `false` → legacy luôn `hi_res`. |
| `INGESTION_OCR_TEXT_CHAR_THRESHOLD` | `60` | Dưới ngưỡng ký tự/trang (sau strip) → route `scan_ocr` (khi auto OCR bật). |
| `INGESTION_TABLE_LINE_THRESHOLD` | `8` | Số đường vẽ PyMuPDF tối thiểu để coi trang “table-like” (khi auto table bật). |
| `INGESTION_HEAVY_FILE_SIZE_BYTES_THRESHOLD` | `15728640` (~15MB) | Cùng `INGESTION_HEAVY_PAGE_COUNT_THRESHOLD` kích hoạt batch nhỏ hơn. |
| `INGESTION_HEAVY_PAGE_COUNT_THRESHOLD` | `40` | Xem `INGESTION_HEAVY_MAX_PAGES_PER_BATCH`. |
| `INGESTION_RETRY_MAX_ATTEMPTS` | `3` | **Worker-lost redelivery cap** — không phải Celery `autoretry_for`. Redis key `smartcope:ingestion:worker_lost:{document_id}` (TTL 24h) chỉ `INCR` khi Celery `delivery_info['redelivered']` là true. Lần giao đầu không tăng counter. Với `N=3`: lần 1 + tối đa 3 redelivery chạy heavy work; redelivery thứ 4 (counter > 3) → `failed` trước download, task ack (không loop vô hạn). **Fresh enqueue** (không redelivered): nếu counter còn > `N` (ví dụ re-upload trong TTL), fail-fast tương tự — xóa key Redis hoặc đợi TTL trước khi thử lại. Counter xóa khi `ready` hoặc catchable `failed`. |
| `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS` | `1800` | Watchdog coi job là stale khi `documents.status=processing`, job `running`, và `(now - ingestion_jobs.updated_at)` vượt ngưỡng. |
| `INGESTION_WATCHDOG_SCAN_BATCH_SIZE` | `100` | Số job tối đa mỗi lần quét trong `reconcile_stale_ingestion_jobs` (queue `maintenance`, Beat mỗi 5 phút). |

**Head-of-line trên một worker heavy:** `worker-heavy` chạy `--concurrency=1`. Một PDF “poison” (OOM lặp) chiếm queue cho đến khi cap kích hoạt. Cận trên stall ≈ `(1 + INGESTION_RETRY_MAX_ATTEMPTS) × avg_oom_cycle` (ví dụ `N=3`, ~4 chu kỳ heavy rồi `failed`). Đây là trade-off có chủ đích thay vì loop vô hạn.

**Scale-out RAM:** Mỗi replica `worker-heavy` có thể giữ một task parse/OCR đỉnh RAM. Tổng peak host ≈ `replicas × peak_per_worker`. Cân nhắc `INGESTION_DISTRIBUTED_LIMIT_ENABLED` + `INGESTION_DISTRIBUTED_MAX_CONCURRENCY` khi tăng replica; tùy chọn `mem_limit` trên service `worker-heavy` trong `docker-compose.yml` (xem comment trong file).

**Known v1 gaps (không sửa bằng env):** whole-file `read()` vẫn load toàn bộ PDF bytes; defer Qdrant upsert có thể tăng peak RAM ở embed phase; batch `hi_res` vẫn có thể OOM trên scan cực nặng — cap vẫn đưa document về `failed` terminal.

**Smart page routing (ADR-0013, shipped):** PyMuPDF probe → per-page `text_fast` / `scan_ocr` / `table_hi_res`; gom batch liên tiếp cùng route. Text-native corpus giảm latency mạnh; mixed PDF chỉ trả OCR/`hi_res` trên trang cần. Log/payload `route_plan` gồm `route_counts`, `batch_count`, `strategy_per_batch`.

**Follow-up (out of scope):** PyMuPDF streaming thay whole-file read; overlap/dedup chunk tại batch boundary; có thể đổi tên env `INGESTION_RETRY_MAX_ATTEMPTS` → `INGESTION_WORKER_LOST_MAX_DELIVERIES` cho rõ semantics.

---

### 4.6. Vietnamese normalization re-ingest runbook (ADR-0011)

Sau khi deploy asymmetric text normalization (`normalize_for_dense` / `normalize_for_sparse`), corpus cũ vẫn searchable qua dense leg nhưng **sparse recall cho query không dấu sẽ lệch** cho đến khi re-ingest xong.

1. Deploy code + verify `GET /healthz` trả `sparse_embedding_model` khớp giữa API và Celery worker, và `sparse_model_ready: true`.
2. Set `NORMALIZATION_DEPLOYED_AT=<deploy-timestamp-utc>` trong `server/.env` (ví dụ `2026-07-12T10:00:00Z`).
3. Kiểm tra log startup: `reingest_pending_count`, `reingest_total_ready_count`, `reingest_completion_pct`.
4. Dry-run (không enqueue):
```bash
cd server
source smartcope/Scripts/activate   # Windows
python scripts/reingest_ready_documents.py --dry-run
```
5. Enqueue re-ingest (xóa Qdrant payload trước, rồi queue `process_document_ingestion` cho từng document `ready`):
```bash
python scripts/reingest_ready_documents.py --enqueue
```
6. Monitor queue `ingestion_heavy` cho đến khi tất cả job `succeeded`; `reingest_completion_pct` tiến về `100.0` khi mọi document `ready` có `ingestion_jobs.finished_at >= NORMALIZATION_DEPLOYED_AT`.
7. Chạy golden recall harness:
```bash
python -m pytest app/tests/test_golden_recall.py -q
```
8. (Tuỳ chọn) Live recall trên corpus thật sau re-ingest:
```bash
GOLDEN_RECALL_LIVE_INTEGRATION=1 python -m pytest app/tests/test_golden_recall.py::test_golden_recall_live_integration_placeholder -q
```

Lưu ý: `process_document_ingestion` **không** xóa Qdrant khi `documents.status=ready` (guard chống re-enqueue nhầm). Script `--enqueue` xóa payload trước khi enqueue để tránh duplicate vectors.


