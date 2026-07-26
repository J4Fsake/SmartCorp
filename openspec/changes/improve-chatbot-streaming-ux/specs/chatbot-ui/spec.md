## MODIFIED Requirements

### Requirement: Streaming answers render token-by-token
The chat client SHALL consume Server-Sent Events from `POST /api/chatbot/ask` using `fetch` + `ReadableStream`, not `EventSource`, because the endpoint requires POST with a JSON body and cookie auth.

#### Scenario: Successful streamed answer
- **WHEN** the client requests `stream: true` and the response `Content-Type` is `text/event-stream`
- **THEN** the client MUST parse `phase`, `metadata`, `token`, and `done` events
- **AND** MUST append each `token` event's `delta` to the visible answer as it arrives
- **AND** MUST populate citations from the `metadata` event as soon as it arrives
- **AND** MUST show localized pipeline status from `phase` events while content is empty

## ADDED Requirements

### Requirement: Pipeline phase notices during streaming
The chatbot UI SHALL map SSE `phase` values to localized `stream.phase.*` notices (VI + EN) while waiting for the first answer token.

#### Scenario: Phase displayed before tokens
- **WHEN** a `phase` event arrives and the assistant message has no content yet
- **THEN** the UI MUST show the locale-appropriate notice for that phase id
