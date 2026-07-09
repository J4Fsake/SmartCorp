# conversation-history Specification

## Purpose
TBD - created by syncing change add-conversation-history. Update Purpose after archive.
## Requirements
### Requirement: Conversation history contextualizes follow-up queries
The system SHALL use the most recent N turns of the active thread to rewrite a follow-up question into a standalone retrieval query, AND clean typos/noise in the same step. The contextualize step MUST run before the intent router so the router classifies the standalone query, not the raw follow-up. The system MUST NOT keep a separate pre-retrieval typo-rewrite branch (`router → REWRITE_QUERY`); query input transformation happens in exactly one place. History MUST be passed to the contextualize step only, and MUST NOT be concatenated into the text embedded or searched against Qdrant. A "turn" is defined as one user message plus its adjacent assistant message (if any). Clarify-only assistant turns (no answer, no citations) MUST be excluded from the history.

The state MUST keep three distinct query fields: `original_query` (raw client message, immutable), `contextualized_query` (standalone + de-noised, the canonical input for router and retrieval), and `rewritten_query` (only produced by grade-retry, derived from `contextualized_query`). No step may write back to `original_query`.

#### Scenario: Follow-up resolved against prior turns
- **WHEN** a thread contains prior turns and a new message depends on them (e.g. "thế còn cái kia?")
- **THEN** the service MUST produce a standalone retrieval query that incorporates the referenced context from prior turns before calling retrieval

#### Scenario: Contextualize runs before router
- **WHEN** an ambiguous follow-up (e.g. "thế còn cái kia?") arrives in a thread with prior turns
- **THEN** the system MUST contextualize it into a standalone query BEFORE the intent router evaluates it, so the router does not route a resolvable follow-up to clarification

#### Scenario: Current message excluded from history
- **WHEN** history is loaded for the contextualize step
- **THEN** the user message of the current turn MUST NOT appear in the history passed to the LLM (history is read before the current message is persisted, or the current message id is excluded)

#### Scenario: Standalone question passes through unchanged
- **WHEN** a new message is already self-contained
- **THEN** the contextualize step MUST return a query semantically equivalent to the original and MUST NOT inject unrelated prior context

#### Scenario: History window is bounded
- **WHEN** a thread has more turns than `CONVERSATION_HISTORY_TURNS` (default 5)
- **THEN** the contextualize step MUST use only the most recent `CONVERSATION_HISTORY_TURNS` turns and MUST NOT pass the full thread to the LLM

#### Scenario: New thread with clean query skips contextualize
- **WHEN** a message arrives on a new thread with no prior turns and the query does not match the noise heuristic (the `rewrite_markers` token list, evaluated directly without invoking the router)
- **THEN** the system MUST treat the message as standalone, MUST NOT call the contextualize LLM, and MUST NOT fail
- **AND** the noise check MUST use the same `rewrite_markers` token list as the router fallback, so the two never diverge

#### Scenario: New thread with typo still cleaned
- **WHEN** a message arrives on a new thread (no history) but contains typos/noise
- **THEN** the contextualize step MUST still run to clean the query, since there is no separate typo-rewrite branch

#### Scenario: Clarify turns excluded from history
- **WHEN** history is loaded and a prior assistant turn was a clarification (no answer, no citations)
- **THEN** that clarify turn MUST be excluded from the history passed to the contextualize step

#### Scenario: Grade-retry rewrites from contextualized query
- **WHEN** retrieval quality is low and the grade-retry rewrite runs
- **THEN** it MUST derive `rewritten_query` from `contextualized_query` and MUST NOT reset to `original_query`

#### Scenario: Router does not emit a separate rewrite route
- **WHEN** the intent router classifies the contextualized query
- **THEN** the router MUST route only to clarification, retrieval, or fallback, and MUST NOT route to a pre-retrieval rewrite node (the `INTENT_ROUTER → REWRITE_QUERY` edge and the `QueryAction.REWRITE` router outcome are removed; only `GRADE → REWRITE_QUERY` grade-retry remains)

#### Scenario: Clarify node uses the contextualized query
- **WHEN** the router routes a query to clarification
- **THEN** the clarify node MUST read `contextualized_query`, not the raw client message or `active_query`/`current_query`

#### Scenario: Contextualize failure falls back to the original query
- **WHEN** the contextualize LLM call times out (`CONTEXTUALIZE_TIMEOUT_MS`) or errors
- **THEN** the system MUST set `contextualized_query` to `original_query`, mark the turn degraded (`contextualize_degraded = true` in audit metadata), and MUST NOT fail the request

#### Scenario: History passed as an explicit state contract
- **WHEN** history is loaded for the contextualize step
- **THEN** it MUST be passed into the graph through a dedicated state field with a defined shape (turns of role + truncated content), loaded once, and MUST NOT require the contextualize node to read the database a second time

### Requirement: Per-message citation persistence
The system SHALL persist citations associated with each assistant message in a dedicated `message_citations` store. Each citation record MUST snapshot `document_id` (as a plain value, not a cascade-deleting foreign key), `document_version_id`, `block_id`, `source_title`, `snippet`, `page_number`, `chunk_id`, and `citation_no` at answer time, plus an `is_orphaned` flag. The citation rows MUST be written in the same transaction as the assistant message and keyed by that message's id.

#### Scenario: Citations saved with assistant message
- **WHEN** the chatbot returns a grounded answer with citations
- **THEN** the system MUST persist one `message_citations` row per citation linked to the assistant message id, with `is_orphaned = false`, in the same transaction as the assistant message

#### Scenario: Assistant message and citations committed atomically
- **WHEN** the assistant message and its citation rows are persisted
- **THEN** they MUST be written in a single database transaction; if either write fails the entire transaction MUST be rolled back, leaving no orphaned message without citations and no citations without a message

#### Scenario: Citations persisted on streaming path
- **WHEN** an answer is produced via the SSE streaming path
- **THEN** the system MUST persist the assistant message and its citation rows together after the stream completes, using the assistant message id as the link

#### Scenario: Citation snapshot survives document deletion
- **WHEN** a document referenced by a stored citation is later deleted
- **THEN** the `message_citations` row MUST NOT be deleted and MUST retain its snapshot fields

#### Scenario: Citations persisted on partial success
- **WHEN** retrieval succeeds but answer generation fails (`partial_success`) or the stream is interrupted
- **THEN** the system MUST persist the assistant message (with whatever content exists, possibly empty) AND the citations produced by the successful retrieval, so the reopened thread shows the sources found

#### Scenario: No citations on abstain or clarify
- **WHEN** the response is `abstain` or `clarify` (retrieval did not run or returned no usable context)
- **THEN** the system MUST persist the assistant message without any `message_citations` rows

#### Scenario: Citation re-write is idempotent
- **WHEN** citations are persisted for a `(thread_id, message_id)` that already has citation rows (retry)
- **THEN** the system MUST replace the existing rows in the same transaction rather than duplicating them

### Requirement: Orphaned citation marking on document deletion
When a document is deleted, the system SHALL mark every `message_citations` row referencing that document as orphaned rather than removing it, via a hook on the convergence point of all soft-delete paths (not only the explicit delete endpoint). The assistant message text MUST remain unchanged. On thread read, the system SHALL treat a citation as orphaned when its `is_orphaned` flag is set OR its source document is no longer active (`deleted_at IS NOT NULL`, `status != 'ready'`, or the `document_id` does not resolve), so a missed hook cannot leak a deleted document.

#### Scenario: Deletion flags citations
- **WHEN** a document is deleted through any path that sets `deleted_at`
- **THEN** the system MUST set `is_orphaned = true` on all `message_citations` rows whose `document_id` matches the deleted document

#### Scenario: Answer text is immutable
- **WHEN** a document is deleted
- **THEN** the stored assistant message `content` MUST NOT be modified

#### Scenario: Missed hook still detected on read
- **WHEN** a thread is read and a citation's `document_id` points to a document that is now inactive but its `is_orphaned` flag was not set
- **THEN** the system MUST still treat that citation as orphaned based on the current document state

#### Scenario: Orphaned citation redacts verbatim content
- **WHEN** a thread is read and a citation is orphaned
- **THEN** the response MUST keep `citation_no`, `is_orphaned = true`, and `source_title`, MUST set `snippet`, `page_number`, `chunk_id`, `document_version_id`, and `block_id` to null, and MUST NOT expose a working link to the deleted document

### Requirement: Permission re-check on thread read
When a thread is read, the system SHALL re-check the requesting user's current access against the source document of each assistant message using the full retrieval contract (`ChatbotContractService.resolve_retrieval_contract` + `assert_document_access`), which covers BOTH user-level `DocumentMembership` AND role-level `DocumentPermission` plus lifecycle gates. The system MUST NOT reimplement a permission check against `DocumentPermission` alone. If the user no longer has access to a source document, the system MUST hide that assistant message's answer content. An answer is masked when the user lost access to ANY non-orphaned source document of that answer; orphaned citations do NOT trigger masking.

#### Scenario: Answer hidden when permission revoked
- **WHEN** a user opens a thread and their current access lacks permission for a non-orphaned document that grounded an assistant answer
- **THEN** the response MUST withhold that answer's content (replace `content` with the masking placeholder, set `is_redacted: true`, and return `citations: []`)

#### Scenario: Answer visible when permission retained
- **WHEN** the user's current access still permits all non-orphaned source documents of an assistant answer
- **THEN** the response MUST return the full answer content and its citations (subject to orphaned-citation marking)

#### Scenario: Access retained via membership not role
- **WHEN** the user has access to a source document only through `DocumentMembership` and not through `DocumentPermission`
- **THEN** the re-check MUST treat the document as authorized and MUST NOT mask the answer

#### Scenario: Answer grounded only on deleted docs is not masked
- **WHEN** every source document of an answer is orphaned (deleted) and the user lost no access to any still-active source document
- **THEN** the answer text MUST remain visible with its citations shown as orphaned, and the answer MUST NOT be masked

#### Scenario: Contract resolved once per thread
- **WHEN** multiple messages in a thread cite the same document
- **THEN** the system MUST collect the unique non-orphaned `document_id` set and resolve the contract once per thread read, not per message

#### Scenario: Re-check uses current role not historical role
- **WHEN** permission is evaluated on thread read
- **THEN** the system MUST use the user's current role and current access, not the role in effect when the answer was generated

### Requirement: Thread title generation
The system SHALL store a `title` on each thread, generated from the first user message when a thread is created. Manual title editing is out of scope for v1 (title is auto-generated only).

#### Scenario: Title generated on thread creation
- **WHEN** a new thread is created from a first user message
- **THEN** the system MUST set `threads.title` derived from that message (truncated to a bounded length)

#### Scenario: Existing thread title preserved
- **WHEN** a follow-up message is appended to an existing thread
- **THEN** the system MUST NOT overwrite the existing title

### Requirement: Thread listing and retrieval API
The system SHALL expose authenticated endpoints to list a user's threads and to retrieve a single thread with its full message and citation history. Responses MUST follow a fixed shape so masking, orphaned citations, and pagination are testable.

#### Scenario: List threads for sidebar
- **WHEN** an authenticated user requests their thread list
- **THEN** the system MUST return threads owned by that user with `id`, `title`, and `updated_at`, ordered by most recently updated, supporting `?limit=` and `?offset=`

#### Scenario: Empty thread list returns 200
- **WHEN** an authenticated user with no threads requests their thread list
- **THEN** the system MUST return `200` with an empty array, not `404`

#### Scenario: Get full thread
- **WHEN** an authenticated user requests a single thread they own
- **THEN** the system MUST return the ordered messages with their persisted citations, after applying permission re-check and orphaned-citation marking, supporting message pagination (`?before=<message_id>&limit=`)

#### Scenario: Thread sort reflects new messages
- **WHEN** a new message is appended to an existing thread
- **THEN** the thread's `updated_at` MUST advance so the thread sorts to the top of the list

#### Scenario: Internal query fields not exposed
- **WHEN** a thread or chat response is returned to the client
- **THEN** the `contextualized_query` and `rewritten_query` fields MUST NOT appear in the public API response (they are audit-log only)

#### Scenario: Thread ownership enforced
- **WHEN** a user requests a thread they do not own
- **THEN** the system MUST return `404 Not Found`

#### Scenario: Unauthenticated caller rejected
- **WHEN** an unauthenticated caller invokes a thread endpoint
- **THEN** the system MUST return `401 Unauthorized`
