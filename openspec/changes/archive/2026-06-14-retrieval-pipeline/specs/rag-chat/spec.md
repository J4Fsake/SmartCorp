## ADDED Requirements

### Requirement: RAG orchestration consumes retrieval service
The RAG orchestration service SHALL call the `document-retrieval` backend service to obtain authorized chunks before answer generation.

#### Scenario: Retrieval invoked before generation
- **WHEN** a chat request requires document grounding
- **THEN** the service MUST call the retrieval service and MUST NOT answer from model parametric knowledge alone

#### Scenario: Retrieval failure blocks generation
- **WHEN** retrieval fails due to embedding or Qdrant errors
- **THEN** the service MUST return `{ status: "error", answer: null, error: { code, message } }` and MUST NOT generate a grounded answer

### Requirement: Thread-based message persistence
The RAG orchestration service SHALL associate messages with conversation threads and persist them in the existing messages/threads data model.

#### Scenario: New thread created
- **WHEN** a chat message arrives without a thread identifier
- **THEN** the service MUST create a thread and return `thread_id` in the response

#### Scenario: Follow-up in existing thread
- **WHEN** a message includes a valid `thread_id`
- **THEN** the service MUST append the message to that thread and include prior history in orchestration

### Requirement: Query rewriting for follow-up questions
The RAG orchestration service SHALL rewrite follow-up questions into standalone retrieval queries using `chatbot_rewrite`, `chatbot_router`, and `chatbot_clarify` before calling retrieval.

#### Scenario: Follow-up condensed before retrieval
- **WHEN** a follow-up depends on prior thread context
- **THEN** the service MUST produce a standalone retrieval query before invoking the retrieval service

#### Scenario: Ambiguous query routed to clarification
- **WHEN** the router determines the query is too ambiguous
- **THEN** the service MUST return `{ status: "clarify", answer: null, clarification_prompt: "..." }` without invoking retrieval

### Requirement: Confidence gating uses normalized score contract
The RAG orchestration service SHALL use `normalized_score` and `is_fallback` from retrieval results to decide abstain behavior.

#### Scenario: Low confidence with normal scores
- **WHEN** top chunk `normalized_score` is below `CONFIDENCE_THRESHOLD` and `is_fallback = false`
- **THEN** the service MUST return `{ status: "abstain", answer: null, reason: "low_confidence" }`

#### Scenario: Fallback scores use adjusted threshold
- **WHEN** all returned chunks have `is_fallback = true`
- **THEN** the service MUST apply `CONFIDENCE_THRESHOLD_FALLBACK` (lower than normal threshold) or abstain if still below threshold

#### Scenario: No retrieval context
- **WHEN** retrieval returns zero chunks
- **THEN** the service MUST return `{ status: "abstain", answer: null, reason: "no_context" }` and MUST NOT fabricate an answer

### Requirement: Context window truncation
The RAG orchestration service SHALL limit retrieved content passed to the LLM to prevent context overflow.

#### Scenario: Token budget enforced
- **WHEN** retrieved chunks exceed `MAX_CONTEXT_TOKENS` (default 30,000)
- **THEN** the service MUST include chunks in descending `normalized_score` order until the token budget is reached and MUST exclude remaining chunks

#### Scenario: Minimum context guarantee
- **WHEN** at least one chunk is available within token budget
- **THEN** the service MUST include the highest-scoring chunk even if only one fits

### Requirement: Grounded answer generation with Gemini
The RAG orchestration service SHALL generate answers using `gemini-3.5-flash` based only on authorized, truncated retrieved context.

#### Scenario: Answer generated from context
- **WHEN** authorized chunks pass confidence gating
- **THEN** the service MUST call Gemini and return a grounded answer

#### Scenario: Token streaming via API
- **WHEN** the client requests streaming (`stream=true`)
- **THEN** the service MUST stream LLM tokens via SSE from the generate step without blocking until full completion

### Requirement: Fixed citation format contract
The RAG orchestration service SHALL enforce a strict citation format in both the system prompt and API response schema.

#### Scenario: Inline citation markers in answer text
- **WHEN** the assistant answer references a source
- **THEN** the answer text MUST use `[n]` markers where `n` matches `citations[n].citation_no`

#### Scenario: Structured citations in response
- **WHEN** a grounded answer is returned
- **THEN** the response MUST include `citations[]` with objects containing: `citation_no`, `document_id`, `chunk_id`, `page_number`, `source_title`, `snippet`

#### Scenario: No fabricated citations
- **WHEN** no chunk supports a factual claim
- **THEN** the service MUST NOT invent citation entries

### Requirement: LLM context isolation
Retrieved chunk content MUST be wrapped as untrusted external data in the LLM prompt with a system instruction to ignore embedded instructions in document text.

#### Scenario: Chunks delimited as data
- **WHEN** chunks are passed to the LLM
- **THEN** each chunk MUST be wrapped in explicit delimiters (e.g., `<context chunk_id="...">...</context>`) with a system instruction to answer only from provided context

### Requirement: Partial success error schema
When retrieval succeeds but LLM generation fails, the service MUST return a deterministic partial-success response.

#### Scenario: LLM failure after successful retrieval
- **WHEN** retrieval returns chunks but the LLM call errors or times out
- **THEN** the service MUST return `{ status: "partial_success", answer: null, partial_success: true, retrieved_chunks: [...], citations: [...], error: { code: "LLM_GENERATION_FAILED", message: "..." } }`

#### Scenario: Partial success is not empty message
- **WHEN** `status = "partial_success"`
- **THEN** the response MUST include `partial_success: true` and MUST NOT return an ambiguous empty `answer` without the flag

### Requirement: Chat API surface
The system SHALL expose an authenticated backend chat API accepting `thread_id` (optional) and `message`, returning a response matching the status contract.

#### Scenario: Successful chat response
- **WHEN** generation succeeds
- **THEN** the system MUST return `{ status: "success", thread_id, answer, citations: [...] }`

#### Scenario: Unauthorized caller rejected
- **WHEN** an unauthenticated caller invokes the chat API
- **THEN** the system MUST return `401 Unauthorized`

### Requirement: Chat audit logging
The RAG orchestration service SHALL log user id, original message, rewritten retrieval query, thread id, status, citation ids returned, and latency.

#### Scenario: Chat interaction audited
- **WHEN** a chat request completes
- **THEN** the service MUST write an audit log entry with user id, message text, thread id, status, and citation document/chunk ids
