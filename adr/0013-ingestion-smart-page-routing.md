# 0013. Ingestion smart page routing

- Status: accepted
- Date: 2026-07-21
- Capability: ingestion-resilience
- Related: ADR-0009

## Interview soundbite

Trước khi parse, PyMuPDF probe từng trang — text đủ dài thì `fast` không OCR; scan thì OCR; bảng thì `hi_res` — rồi gom batch liên tiếp cùng route, giữ physical batching ADR-0009.

## 1. Ngữ cảnh (Context)

ADR-0009 giới hạn RAM parse stage bằng physical page subsets (`pypdf` → `partition_pdf`), nhưng mọi trang vẫn dùng cùng strategy/OCR/`hi_res` theo flag global. Corpus hỗn hợp (ebook text-native + scan + bảng) trả giá `hi_res` + OCR trên toàn file, gây latency và RAM cao không cần thiết. Các knob `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO` và `INGESTION_HEAVY_*` đã có trong config nhưng chưa được đọc.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Giữ global `hi_res` + OCR | Đơn giản | Chậm trên text-native | Loại |
| 2 | MIME / upload metadata routing | Không probe | Không phân biệt mixed PDF | Loại |
| 3 | PyMuPDF per-page probe + route batches | Rẻ; mixed corpus | Heuristic bảng v1 có false positive | **Chọn** |
| 4 | LlamaParse / cloud parser | Chất lượng cao | Chi phí + scope lớn | Follow-up change |

## 3. Quyết định (Decision)

- Phase A SHALL probe PDF bytes once via **PyMuPDF** (`server/app/services/pdf_page_probe.py`) trước physical batching.
- Route classes per page:
  - `text_fast`: `strategy=fast`, OCR off, no table structure.
  - `scan_ocr`: `strategy=fast`, Image OCR on (`INGESTION_OCR_LANGUAGES`).
  - `table_hi_res`: `strategy=hi_res`, `infer_table_structure=true`; OCR only when page is text-empty.
- **Kill-switch precedence:** `INGESTION_ENABLE_OCR=false` → never OCR; `INGESTION_ENABLE_TABLE_EXTRACTION=false` → never `hi_res`. When `INGESTION_ENABLE_TABLE_EXTRACTION_AUTO=false` and table extraction on → legacy always-`hi_res`. When `INGESTION_ENABLE_OCR_AUTO=false` and OCR on → legacy always-OCR.
- Consecutive pages with identical partition kwargs SHALL group into one physical batch, capped by adaptive batch size (`INGESTION_MAX_PAGES_PER_BATCH`, heavy doc → `INGESTION_HEAVY_MAX_PAGES_PER_BATCH`).
- ADR-0009 contracts unchanged: sequential batches, deferred Qdrant upsert, worker-lost cap, whole-file `read()` v1 gap.
- Stage timings `ocr_ms` / `table_extract_ms` SHALL record wall-clock per route batch (not synthetic multipliers).
- Gemini embedding SHALL retry transient 429/5xx with bounded backoff (`gemini_client.gemini_batch_embed_texts`).

## 4. Hệ quả (Consequences)

### Lợi ích

- Text-native PDFs (EN/VI ebooks) parse nhanh hơn nhiều (`fast`, no Detectron2/OCR).
- Mixed docs chỉ trả `hi_res`/OCR trên trang cần.
- Production knobs (`AUTO`, `HEAVY_*`) có hiệu lực; observability qua `route_plan` log/payload.

### Trade-offs

- Probe + heuristic bảng v1 có thể false-positive → thêm `hi_res` trên vài trang.
- Batch boundary chunk overlap vẫn out of scope (ADR-0009).
- Embed-phase RAM spike vẫn là known gap.

## 5. Implementation pointers

- `server/app/services/pdf_page_probe.py` — probe, route plan, batch grouping
- `server/app/services/ingestion_service.py` — Phase A smart routing loop
- `server/app/services/chunking_service.py` — per-batch `strategy` / OCR / table overrides
- `server/app/core/config.py` — `INGESTION_OCR_TEXT_CHAR_THRESHOLD`, `INGESTION_ENABLE_OCR_AUTO`, `INGESTION_HEAVY_MAX_PAGES_PER_BATCH`
- Tests: `test_pdf_page_probe.py`, `test_ingestion_smart_routing.py`
