# chatbot-ui Specification

## Purpose
TBD - created by archiving change wire-chatbot-chat-ui. Update Purpose after archive.
## Requirements
### Requirement: Chatbot page sends real queries to the backend
The chatbot page SHALL submit user messages to `POST /api/chatbot/ask` with cookie-based authentication and render the backend response, replacing all mock chat data.

#### Scenario: User submits a question
- **WHEN** an authenticated user types a message and submits it
- **THEN** the page MUST call `POST /api/chatbot/ask` with `{ message, thread_id?, stream }` and include credentials (cookies)
- **AND** the user message MUST appear immediately in the conversation while the request is in flight

#### Scenario: Thread id reused across turns
- **WHEN** the backend returns a `thread_id` in the first response of a session
- **THEN** the page MUST send that same `thread_id` on subsequent messages in the same conversation

#### Scenario: New chat resets the thread
- **WHEN** the user starts a new chat
- **THEN** the page MUST clear the conversation and omit `thread_id` on the next request so the backend creates a new thread

### Requirement: Streaming answers render token-by-token
The chat client SHALL consume Server-Sent Events from `POST /api/chatbot/ask` using `fetch` + `ReadableStream`, not `EventSource`, because the endpoint requires POST with a JSON body and cookie auth.

#### Scenario: Successful streamed answer
- **WHEN** the client requests `stream: true` and the response `Content-Type` is `text/event-stream`
- **THEN** the client MUST parse `metadata`, `token`, and `done` events in order
- **AND** MUST append each `token` event's `delta` to the visible answer as it arrives
- **AND** MUST populate citations from the `metadata` event

#### Scenario: Stream fails midway
- **WHEN** an `error` event with `status: "partial_success"` arrives during streaming
- **THEN** the client MUST keep the partial answer already rendered
- **AND** MUST surface a non-blocking notice that generation was incomplete

#### Scenario: Non-streaming JSON response
- **WHEN** the response `Content-Type` is `application/json` (clarify, abstain, or error paths)
- **THEN** the client MUST parse it as a `ChatResponse` object and MUST NOT attempt SSE parsing

### Requirement: All response statuses are rendered distinctly
The chatbot page SHALL render each backend `status` value with a distinct, user-understandable presentation.

#### Scenario: success
- **WHEN** `status` is `success`
- **THEN** the answer text and its citations MUST be displayed

#### Scenario: clarify
- **WHEN** `status` is `clarify`
- **THEN** the `clarification_prompt` MUST be shown as an assistant message asking the user to refine the question
- **AND** no citations are required

#### Scenario: abstain
- **WHEN** `status` is `abstain`
- **THEN** the page MUST show that no grounded answer is available, reflecting `abstain_reason` (`no_context` or `low_confidence`)

#### Scenario: partial_success
- **WHEN** `status` is `partial_success`
- **THEN** any partial answer MUST remain visible and the page MUST indicate the answer may be incomplete

#### Scenario: error
- **WHEN** `status` is `error` or the request fails at the network layer
- **THEN** the page MUST display the `error.message` (or a generic fallback) without crashing, and allow the user to retry

### Requirement: Citations are sourced from backend response
The InsightsPanel SHALL display the "Sources Cited" list from the backend `citations[]`, and SHALL NOT carry the unused mock `nodes` prop or the hardcoded performance widget.

#### Scenario: Answer has citations
- **WHEN** a response includes one or more `citations`
- **THEN** each cited source MUST be listed with its `source_title` (fallback `document_id` when title is empty) and `page_number` when present

#### Scenario: Citations are non-navigable
- **WHEN** a cited source is rendered
- **THEN** it MUST be displayed as a non-clickable item (no document viewer is in scope), and MUST NOT render a placeholder `#` link

#### Scenario: Answer has no citations
- **WHEN** a response has an empty `citations` array (e.g. abstain or clarify)
- **THEN** the Sources Cited list MUST show an empty state rather than mock sources

#### Scenario: Unused agent-flow nodes prop removed
- **WHEN** the InsightsPanel renders
- **THEN** the `nodes` prop and the `MOCK_NODES` data MUST be removed, because the backend does not stream per-node progress and the panel never rendered them

#### Scenario: Hardcoded performance widget removed
- **WHEN** the InsightsPanel renders
- **THEN** the hardcoded performance widget (e.g. `124.5 tps`, the 85% bar) MUST NOT be displayed, because no backend metric backs it

### Requirement: Chatbot route requires authentication
The `/chatbot` route SHALL be protected so that only authenticated users reach it.

#### Scenario: Unauthenticated visitor
- **WHEN** a visitor without a valid session opens `/chatbot`
- **THEN** they MUST be redirected to `/login`

#### Scenario: Authenticated user of any role
- **WHEN** an authenticated user (any role) opens `/chatbot`
- **THEN** the chat page MUST load and display their real identity in the sidebar

### Requirement: Sidebar shows real user without a backend avatar
The sidebar SHALL display the authenticated user from `getCurrentUser()`, which returns no `avatar` field.

#### Scenario: User has no avatar
- **WHEN** the sidebar renders the current user
- **THEN** it MUST show initials derived from `name` on a colored circle
- **AND** it MUST NOT render a broken or external mock image

#### Scenario: User identity displayed
- **WHEN** an authenticated user opens `/chatbot`
- **THEN** the sidebar MUST show their real `name` and `role`

### Requirement: Recent Queries empty until thread history exists
The sidebar "Recent Queries" list SHALL show an empty state, because the thread-listing API is out of scope (Feature 2).

#### Scenario: No thread history API available
- **WHEN** the chatbot page loads
- **THEN** Recent Queries MUST show an empty state (e.g. "No conversations yet")
- **AND** MUST NOT display hardcoded mock query titles

### Requirement: Answer rendered as plain text
The assistant answer SHALL be rendered as plain text in this change, preserving line breaks; rich markdown rendering is out of scope.

#### Scenario: Answer contains line breaks
- **WHEN** an answer with multiple lines is displayed
- **THEN** line breaks MUST be preserved
- **AND** the client MUST NOT require a markdown rendering library

### Requirement: Unbacked UI controls remain non-functional
Controls without a backend (Quick Actions, Model/Length selectors, thumbs up/down) SHALL remain visible but non-functional in this change, to keep the demo scope focused.

#### Scenario: User clicks an unbacked control
- **WHEN** the user clicks a Quick Action, changes a selector, or clicks thumbs up/down
- **THEN** the app MUST NOT error
- **AND** the control MUST NOT claim a backend effect it does not have

