# Improve chatbot streaming UX

## Why

Streamed asks felt broken: the UI showed an empty streaming bubble while the full RAG graph ran synchronously before any SSE bytes. Citations arrived late because `onMetadata` was not wired.

## What changes

- Early `text/event-stream` on `stream=true` with `phase` events during LangGraph execution
- Clarify/abstain/error terminate via SSE `done` (not late JSON)
- Client shows localized phase text and citations from `metadata` immediately

## Out of scope

- Retrieval/Gemini latency improvements
- Non-stream JSON contract changes
