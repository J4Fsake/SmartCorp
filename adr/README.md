# Architecture Decision Records (ADR)

Thư mục này lưu **quyết định kiến trúc bền vững** của SmartCope — tồn tại ngoài vòng đời từng OpenSpec change.

## Cách đọc nhanh

| Mục tiêu | Đọc gì |
|----------|--------|
| Ôn phỏng vấn (tại sao chọn X?) | `Interview soundbite` + mục **Alternatives** trong từng ADR |
| Hiểu ràng buộc kiến trúc | Mục **Decision** + **Consequences** |
| Tìm code liên quan | Mục **Implementation pointers** (có thể lỗi thời khi refactor) |
| Đang implement gì | `openspec/changes/*/tasks.md` — không phải ADR |
| Contract hành vi | `openspec/specs/` hoặc `openspec/changes/*/specs/` |

## Quy tắc

1. **Bất biến**: ADR đã `accepted` không được sửa. Muốn đổi → tạo ADR mới với `Supersedes: ADR-NNNN`.
2. **Đặt tên file**: `NNNN-kebab-title.md` (số tăng dần, không tái sử dụng).
3. **Một ADR = một quyết định kiến trúc** — không gom nhiều quyết định không liên quan.
4. **Template**: `openspec/schemas/spec-driven-with-adr/templates/adr.md` (MADR-medium).

## ADR hiện có

| ID | Title | Capability | Status |
|----|-------|------------|--------|
| 0001 | SmartCope core architecture stack | (platform) | accepted |
| 0002 | Retrieval pipeline order with permission gate | document-retrieval | accepted |
| 0003 | Over-fetch to compensate PG permission filter | document-retrieval | accepted |
| 0004 | Normalized score and fallback flag contract | document-retrieval | accepted |
| 0005 | Pluggable reranker with BGE default | document-retrieval | accepted |
| 0006 | Backend RAG orchestration contract | rag-chat | accepted |
| 0007 | Conversation history lifecycle (citation persistence + permission re-check) | conversation-history | accepted |
| 0008 | Ingestion OOM prevention and worker-lost retry cap | ingestion-resilience | superseded by ADR-0009 |
| 0009 | Ingestion resilience — physical batching, redelivery cap, deferred upsert | ingestion-resilience | accepted |
| 0010 | Query-time sparse embedding symmetry | document-retrieval | accepted |
| 0011 | Vietnamese text normalization for retrieval | document-retrieval | accepted |
| 0012 | Multilingual grade contract and grade-retry query resolution | rag-chat | accepted |
| 0013 | Ingestion smart page routing | ingestion-resilience | accepted |
| 0014 | Early SSE and phase events for streamed chatbot asks | rag-chat, chatbot-ui | accepted |

## Liên kết OpenSpec

- Schema: `spec-driven-with-adr` trong `openspec/config.yaml`
- Bước workflow: `proposal → specs → design → adr → tasks`
- **Execution:** Beads (`bd ready`) là nguồn sự thật; `tasks.md` mirror — sync checkbox khi `bd close`
- Chi tiết workflow: `AGENTS.md`, `openspec/AGENTS.md`
