## 1. Specs

- [x] Delta `rag-chat` — phase SSE + stream terminal `done`
- [x] Delta `chatbot-ui` — phase UI + metadata citations
- [x] Delta `conversation-history` — persist-after-stream unchanged

## 2. Backend

- [x] Early `StreamingResponse` + `_stream_ask` with `flow.stream`
- [x] `_GRAPH_NODE_PHASE` mapping + initial flush phase
- [x] Clarify/abstain/error via SSE `done`

## 3. Frontend

- [x] `onPhase` / `onMetadata` in `chat-api.ts` + `page.tsx`
- [x] `stream.phase.*` i18n + `ChatMessage` phase display

## 4. Docs

- [x] ADR-0014 + `chatbot_workflow.md` streaming section
