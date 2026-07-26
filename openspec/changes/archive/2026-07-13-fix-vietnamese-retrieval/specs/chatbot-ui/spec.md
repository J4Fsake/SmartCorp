## MODIFIED Requirements

### Requirement: Streaming answers render token-by-token
The chat client SHALL consume Server-Sent Events from `POST /api/chatbot/ask` using `fetch` + `ReadableStream`, not `EventSource`, because the endpoint requires POST with a JSON body and cookie auth.

#### Scenario: Successful streamed answer
- **WHEN** the client requests `stream: true` and the response `Content-Type` is `text/event-stream`
- **THEN** the client MUST parse `metadata`, `token`, and `done` events in order
- **AND** MUST append each `token` event's `delta` to the visible answer as it arrives
- **AND** MUST populate citations from the `metadata` event

#### Scenario: Stream fails midway — error event received
- **WHEN** an `error` SSE event arrives during streaming
- **THEN** the client MUST keep the partial answer already rendered
- **AND** MUST NOT attempt to re-parse the `error` event as a `done` event
- **AND** MUST continue processing subsequent events until `done` is received
- **AND** MUST display a user-facing notice mapped from `error.code` (see Partial success error codes requirement)

#### Scenario: done event is source of truth for partial_success
- **WHEN** the `done` SSE event is received
- **THEN** the client MUST use `done.status` as the definitive `partial_success` flag, regardless of whether a prior `error` event was received

#### Scenario: Connection lost mid-stream — no server error event
- **WHEN** the `ReadableStream` throws or closes without the server having emitted an `error` or `done` event (network drop, client abort)
- **THEN** the client MUST keep any partial answer already rendered
- **AND** MUST surface a `NETWORK_INTERRUPTED` notice (distinct from `LLM_STREAM_TIMEOUT`)
- **AND** MUST set `result.error.code = "NETWORK_INTERRUPTED"` for downstream handling

#### Scenario: Non-streaming JSON response
- **WHEN** the response `Content-Type` is `application/json` (clarify, abstain, or error paths)
- **THEN** the client MUST parse it as a `ChatResponse` object and MUST NOT attempt SSE parsing

## ADDED Requirements

### Requirement: Partial success error codes surfaced in UI
The chatbot UI SHALL map backend stream `error.code` values to distinct, localized notice text so users can distinguish generation failures from retrieval abstain outcomes in this **bilingual (VI + EN)** product. Notices SHALL be locale-aware: the displayed language is determined by the user's locale setting or, when unavailable, by the router-detected `language` field (`vi` → Vietnamese notice, `en` or unknown → English notice). Both locales MUST be supported for every normative error code below.

The following `error.code` values and their normative i18n keys are:

| `error.code` | i18n key | Purpose |
|---|---|---|
| `LLM_QUOTA_EXHAUSTED` | `stream.error.LLM_QUOTA_EXHAUSTED` | AI quota exhausted |
| `LLM_STREAM_TIMEOUT` | `stream.error.LLM_STREAM_TIMEOUT` | Response timed out |
| `LLM_GENERATION_FAILED` | `stream.error.LLM_GENERATION_FAILED` | Generic generation failure |
| `NETWORK_INTERRUPTED` | `stream.error.NETWORK_INTERRUPTED` | Client-side connection loss |

#### Scenario: Quota exhausted — Vietnamese locale
- **WHEN** a stream `error` event includes `error.code = LLM_QUOTA_EXHAUSTED` and user locale is `vi`
- **THEN** the UI MUST show the Vietnamese text for key `stream.error.LLM_QUOTA_EXHAUSTED` (e.g., "Hạn mức AI đã hết, câu trả lời có thể chưa đầy đủ.")

#### Scenario: Quota exhausted — English locale
- **WHEN** a stream `error` event includes `error.code = LLM_QUOTA_EXHAUSTED` and user locale is `en`
- **THEN** the UI MUST show the English text for key `stream.error.LLM_QUOTA_EXHAUSTED` (e.g., "AI quota exhausted — answer may be incomplete.")

#### Scenario: Stream timeout — Vietnamese locale
- **WHEN** a stream `error` event includes `error.code = LLM_STREAM_TIMEOUT` and user locale is `vi`
- **THEN** the UI MUST show the Vietnamese text for key `stream.error.LLM_STREAM_TIMEOUT` (e.g., "Phản hồi bị gián đoạn do quá thời gian, câu trả lời có thể chưa đầy đủ.")

#### Scenario: Stream timeout — English locale
- **WHEN** a stream `error` event includes `error.code = LLM_STREAM_TIMEOUT` and user locale is `en`
- **THEN** the UI MUST show the English text for key `stream.error.LLM_STREAM_TIMEOUT` (e.g., "Response timed out — answer may be incomplete.")

#### Scenario: Network interrupted notice
- **WHEN** `result.error.code = NETWORK_INTERRUPTED` (set by client on connection loss)
- **THEN** the UI MUST show a locale-appropriate notice for key `stream.error.NETWORK_INTERRUPTED` distinguishable from server-side timeout

#### Scenario: Generic generation failure or absent code
- **WHEN** `error.code` is `LLM_GENERATION_FAILED` or the `error` object is absent
- **THEN** the UI MUST show the generic locale-appropriate incomplete-generation notice for key `stream.error.LLM_GENERATION_FAILED`

### Requirement: Consistent localization for non-streaming outcomes
The chatbot UI SHALL apply the same i18n mechanism to abstain and clarify outcomes as to stream error notices, so all assistant-generated status messages use one localization system rather than a mix of hardcoded strings and i18n keys.

#### Scenario: Abstain low-confidence uses i18n key
- **WHEN** response status is `abstain` with reason `low_confidence`
- **THEN** the UI MUST render text from i18n key `abstain.low_confidence` (not a hardcoded English string)
- **AND** the key MUST have both `vi` and `en` translations

#### Scenario: Visual distinction between abstain and partial_success
- **WHEN** response status is `abstain`
- **THEN** the UI MUST render a neutral (non-amber) indicator
- **WHEN** response status is `partial_success`
- **THEN** the UI MUST render an amber warning indicator
- **RATIONALE** Abstain means retrieval found nothing reliable; partial_success means retrieval succeeded but generation failed — these are fundamentally different failure modes and must not look identical to users
