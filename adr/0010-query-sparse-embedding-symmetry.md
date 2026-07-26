# 0010. Query-time sparse embedding symmetry

- Status: accepted
- Date: 2026-07-09
- Capability: document-retrieval

## Interview soundbite

Ingest đã embed BM25 nhưng API query truyền `_sparse_model=None` nên hybrid search mất chân keyword — ta bắt buộc factory sparse dùng chung giữa ingest và query để RRF fusion hoạt động đúng thiết kế ADR-0002.

## 1. Ngữ cảnh (Context)

ADR-0002 quy định pipeline `Embed → Qdrant hybrid → PG re-check → Rerank`. Archived spec `document-retrieval` yêu cầu dense + sparse cùng model với ingestion. Code hiện tại: `ingestion_tasks.py` load `SparseTextEmbedding("Qdrant/bm25")`, nhưng `retrieval.py` và `chatbot.py` khởi tạo `EmbeddingService(client=None, _sparse_model=None)`, khiến `embed_sparse` trả indices/values rỗng lúc query. Với tiếng Việt, mất sparse leg làm recall keyword (kể cả không dấu) suy giảm mạnh.

## 2. Các giải pháp thay thế (Alternatives Considered)


| #   | Phương án                                                     | Ưu điểm                                           | Nhược điểm                                                   | Kết luận |
| --- | ------------------------------------------------------------- | ------------------------------------------------- | ------------------------------------------------------------ | -------- |
| 1   | Chỉ dense lúc query, giữ sparse ở ingest                      | Không load model ở API                            | Asymmetric index; RRF sparse prefetch vô nghĩa; vi phạm spec | Loại     |
| 2   | Factory singleton sparse + shared `build_embedding_service()` | Đối xứng ingest/query; một lần load model/process | Tốn RAM API worker                                           | **Chọn** |
| 3   | Sparse on-demand per request                                  | Đơn giản code                                     | Latency cao; không scale                                     | Loại     |




## 3. Quyết định (Decision)

- Query-time retrieval (API `/retrieve` và chatbot retrieval node) SHALL dùng `EmbeddingService` có sparse model loaded qua `embedding_factory.build_embedding_service()`.
- Sparse model SHALL là process-scoped singleton (`get_sparse_model()`).
- `SPARSE_EMBEDDING_MODEL` (default `Qdrant/bm25`) SHALL được dùng nhất quán cho ingestion và query.
- Với query text non-empty, sparse vector MUST có indices và values trước khi gọi Qdrant; failure MUST map `EMBEDDING_ERROR`.



## 4. Hệ quả (Consequences)



### Lợi ích

- Hybrid RRF hoạt động đúng thiết kế; cải thiện recall tiếng Việt qua keyword leg.
- Một contract embed duy nhất cho ingest và query.



### Trade-offs / điểm yếu

- API process tốn thêm RAM cho fastembed BM25 model.
- Cold start lần đầu có thể chậm vài giây nếu model chưa cache.

### Rủi ro và giảm thiểu

- [Model load fail trên Windows/dev] → log rõ; fail fast `EMBEDDING_ERROR`; `/healthz` trả 503 khi `sparse_model_ready=false`.
- [Cold-load OOM với uvicorn --reload] → Compose bỏ `--reload`; pre-warm lúc startup; bake model vào Docker image (`FASTEMBED_CACHE_PATH`).
- [Duplicate factory logic] → một module `embedding_factory.py`; ingestion task import cùng factory.



## 5. Implementation pointers (không bền — chỉ định vị code)


| Mục           | Vị trí                                                             |
| ------------- | ------------------------------------------------------------------ |
| Factory       | `server/app/services/embedding_factory.py`                         |
| API wiring    | `server/app/routers/retrieval.py`, `server/app/routers/chatbot.py` |
| Ingestion     | `server/app/tasks/ingestion_tasks.py`                              |
| Config        | `SPARSE_EMBEDDING_MODEL`, `settings.SPARSE_EMBEDDING_MODEL`        |
| OpenSpec spec | `openspec/specs/document-retrieval/spec.md`                        |
| Change nguồn  | `openspec/changes/fix-vietnamese-retrieval/`                       |




## Related

- ADR liên quan: ADR-0001, ADR-0002
- Spec: `document-retrieval`

