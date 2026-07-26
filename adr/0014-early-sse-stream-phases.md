# 0014. Early SSE and phase events for streamed chatbot asks

- Status: accepted
- Date: 2026-07-26
- Capability: rag-chat, chatbot-ui

## Interview soundbite

When `stream=true`, the API MUST open SSE immediately and emit `phase` events as LangGraph nodes complete, then stream answer tokens. This fixes the false-streaming UX where users saw an empty bubble for the entire RAG pipeline before any SSE bytes arrived.

## 1. Ngữ cảnh (Context)

- Prior behavior: `flow.invoke()` ran synchronously before `StreamingResponse`, so TTFB included full contextualize → retrieve → grade latency with no client feedback.
- `chatbot-ui` spec already required citations from the `metadata` SSE event; the client did not wire `onMetadata`.
- Clarify/abstain on `stream=true` returned late JSON while the UI showed an empty streaming bubble.

## 2. Các giải pháp thay thế (Alternatives Considered)

| # | Phương án | Ưu điểm | Nhược điểm | Kết luận |
|---|-----------|---------|------------|----------|
| 1 | Client-only loading states | No backend change | Misleading; no real progress; citations still late | Loại |
| 2 | Early SSE + `phase` via `flow.stream()` | Honest progress; citations early; single POST contract | Graph still blocks token generation | **Chọn** |
| 3 | Split retrieval JSON + generation SSE | Citations earliest possible | Two round-trips; breaks cookie auth simplicity | Loại |

## 3. Quyết định (Decision)

- When `stream=true`, `POST /chatbot/ask` MUST return `text/event-stream` immediately after persisting the user message.
- The generator MUST run LangGraph with `stream_mode="updates"` inside a request-scoped `SessionLocal()` and emit `phase` after each mapped node completes.
- SSE sequence: `phase*` → `metadata?` → `token*` → `error?` → `done`.
- Clarify, abstain, and error outcomes on the stream path MUST terminate with a `done` event (not JSON).
- `stream=false` remains JSON-only (`invoke` path unchanged).

## 4. Hệ quả (Consequences)

### Lợi ích

- Perceived latency improves: users see pipeline progress and citations before answer tokens.
- Stream contract is self-contained for all terminal statuses.

### Trade-offs / điểm yếu

- RAG latency before first token is unchanged; only feedback improves.
- Generator holds a DB session for the graph duration.

### Rủi ro và giảm thiểu

- Proxy buffering → `X-Accel-Buffering: no` + immediate first `phase` yield.
- Request-scoped session closed before body → fresh `SessionLocal()` in generator (existing stream persist pattern).

## 5. Implementation pointers (không bền — chỉ định vị code)

| Mục | Vị trí |
|-----|--------|
| Early SSE generator | `server/app/routers/chatbot.py` → `_stream_ask` |
| Phase map | `_GRAPH_NODE_PHASE` in same file |
| Client SSE parser | `client/lib/chat-api.ts` |
| Phase UI | `client/app/chatbot/page.tsx`, `ChatMessage.tsx`, `chat-i18n.ts` |
| OpenSpec change | `openspec/changes/improve-chatbot-streaming-ux/` |

## Related

- ADR liên quan: ADR-0006, ADR-0007
- Spec: `rag-chat`, `chatbot-ui`, `conversation-history`
