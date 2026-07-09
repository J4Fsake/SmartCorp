# rag-chat Specification

## Purpose
TBD - created by syncing change add-conversation-history. Update Purpose after archive.
## Requirements
### Requirement: Query rewriting for follow-up questions
The RAG orchestration service SHALL rewrite follow-up questions into standalone retrieval queries in a single contextualize step that runs BEFORE the intent router, using the most recent N turns of conversation history (`CONVERSATION_HISTORY_TURNS`, default 5) as context. This contextualize step ALSO performs typo/noise cleaning, replacing the former `router → REWRITE_QUERY` pre-retrieval branch, which MUST be removed. History MUST inform the contextualize step only and MUST NOT be concatenated into the embedded or BM25-searched query text. The grade-retry rewrite branch (`GRADE → REWRITE_QUERY`) remains and MUST operate on the contextualized query, never resetting to the raw message.

#### Scenario: Follow-up condensed before retrieval
- **WHEN** a follow-up depends on prior thread context
- **THEN** the service MUST produce a standalone retrieval query before invoking the retrieval service

#### Scenario: Contextualize runs before router
- **WHEN** any message arrives
- **THEN** the contextualize step MUST run before the intent router so the router classifies the contextualized query, and there MUST NOT be a separate pre-retrieval typo-rewrite node after the router

#### Scenario: Typo cleaning folded into contextualize
- **WHEN** a query contains typos or noise (the case the former router→REWRITE branch handled)
- **THEN** the contextualize step MUST clean it in the same call that produces the standalone query, and no separate rewrite node may overwrite the contextualized query before first retrieval

#### Scenario: History bounded at contextualize step
- **WHEN** the active thread has more turns than `CONVERSATION_HISTORY_TURNS`
- **THEN** the service MUST pass only the most recent `CONVERSATION_HISTORY_TURNS` turns to the contextualize step

#### Scenario: Ambiguous query routed to clarification
- **WHEN** the router determines the contextualized query is too ambiguous
- **THEN** the service MUST return `{ status: "clarify", answer: null, clarification_prompt: "..." }` without invoking retrieval

### Requirement: Thread-based message persistence
The RAG orchestration service SHALL associate messages with conversation threads and persist them in the existing messages/threads data model. On thread creation the service SHALL set a `title` derived from the first user message. When an assistant answer includes citations, the service SHALL persist those citations to `message_citations` linked to the assistant message.

#### Scenario: New thread created with title
- **WHEN** a chat message arrives without a thread identifier
- **THEN** the service MUST create a thread, set `title` from the first user message, and return `thread_id` in the response

#### Scenario: Follow-up in existing thread
- **WHEN** a message includes a valid `thread_id`
- **THEN** the service MUST append the message to that thread and include prior history in the contextualize step

#### Scenario: Assistant citations persisted
- **WHEN** the service returns a grounded answer with citations
- **THEN** the service MUST persist each citation to `message_citations` linked to the stored assistant message
