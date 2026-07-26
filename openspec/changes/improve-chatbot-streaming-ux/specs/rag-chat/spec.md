## ADDED Requirements

### Requirement: Streamed asks open SSE before graph completion
When `stream=true`, the API SHALL return `text/event-stream` immediately after persisting the user message and SHALL run LangGraph inside the response generator.

#### Scenario: Phase events during graph
- **WHEN** the client requests `stream: true`
- **THEN** the server MUST emit `phase` SSE events as mapped graph nodes complete
- **AND** MUST emit `phase: generate` immediately before Gemini token streaming

#### Scenario: Stream terminal outcomes via done
- **WHEN** the graph ends in clarify, abstain, or error on the stream path
- **THEN** the server MUST emit a terminal `done` event with the full status payload
- **AND** MUST NOT return `application/json` for that request

### Requirement: SSE event sequence for streamed asks
The stream path SHALL follow: `phase*` → optional `metadata` → `token*` → optional `error` → `done`.

#### Scenario: Successful streamed answer
- **WHEN** retrieval succeeds and `stream_ready` is true
- **THEN** the server MUST emit `metadata` before tokens
- **AND** MUST still emit `done` after optional `error`
