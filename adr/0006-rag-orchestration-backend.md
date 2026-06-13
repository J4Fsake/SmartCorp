# 0006. Backend RAG orchestration contract

- Status: accepted
- Date: 2026-06-10
- Capability: rag-chat

## Interview soundbite

RAG backend: rewrite follow-up → gọi retrieval service → truncate context → generate với `gemini-3.5-flash` — citation bắt buộc `[n]` inline + JSON `citations[]`; abstain khi score thấp; `partial_success` khi retrieval OK nhưng LLM lỗi.

## 1. Ngữ cảnh (Context)

Retrieval service (ADR-0002–0005) trả chunk thô với score contract. Cần lớp orchestration sinh câu trả lời grounded, hỗ trợ thread/follow-up, không chứa logic UI. ADR-0001 tách UI khỏi backend RAG.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | LLM trả lời trực tiếp không retrieval | Đơn giản | Hallucination; không citation từ tài liệu nội bộ | Loại |
| 2 | Retrieval + LLM trong một service monolith | Ít network hop | Khó tái dùng retrieval cho search-only API | Loại |
| 3 | Retrieval service riêng + RAG orchestration tiêu thụ output | Tách search API và chat API; contract rõ | Thêm latency orchestration | **Chọn** |
| 4 | Parametric knowledge bổ sung khi retrieval thiếu | Trả lời “đủ” hơn | Vi phạm grounded Q&A; khó audit | Loại |

## 3. Quyết định (Decision)

RAG orchestration backend SHALL:

- Rewrite follow-up qua `chatbot_rewrite` / `chatbot_router` / `chatbot_clarify` trước retrieval.
- Gọi retrieval service; MUST NOT trả lời từ parametric knowledge alone khi cần grounding.
- Truncate context: tối đa `MAX_CONTEXT_TOKENS` (mặc định 30.000), ưu tiên chunk score cao.
- Citation format bắt buộc: `[n]` inline + JSON `citations[]` trong response.
- Abstain khi no-result hoặc `normalized_score` dưới threshold (threshold khác khi `is_fallback=true`).
- LLM: `gemini-3.5-flash`; hỗ trợ token streaming qua API (SSE) — contract backend only.
- Khi retrieval OK nhưng LLM lỗi: `status: "partial_success"`, `answer: null`, kèm `retrieved_chunks` + `error`.

## 4. Hệ quả (Consequences)

### Lợi ích

- Answer grounded với citation traceable.
- Status contract rõ (`success`, `abstain`, `clarify`, `partial_success`, `error`).
- Thread-based conversation với query rewriting.

### Trade-offs / điểm yếu

- Latency cascade (rewrite + retrieve + generate).
- Ngưỡng abstain chưa chốt — phụ thuộc `eval/retrieval/` baseline.

### Rủi ro và giảm thiểu

- [Latency cao] → SSE streaming ở generate step; semantic cache ngoài scope v1
- [Context overflow] → `MAX_CONTEXT_TOKENS` + truncation theo score
- [LLM lỗi sau retrieval thành công] → `partial_success` schema, không mất chunks đã retrieve

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Module / service | `server/app/core/chatbot_flow.py`, `server/app/core/langgraph_flow.py` |
| API | `POST /chatbot/ask` hoặc `POST /api/chat` |
| Config | `MAX_CONTEXT_TOKENS`, confidence thresholds |
| OpenSpec spec | `openspec/changes/retrieval-pipeline/specs/rag-chat/spec.md` |
| Change nguồn | `openspec/changes/retrieval-pipeline/` |

## Related

- ADR liên quan: ADR-0001, ADR-0004
- Spec: `rag-chat`, `document-retrieval`
