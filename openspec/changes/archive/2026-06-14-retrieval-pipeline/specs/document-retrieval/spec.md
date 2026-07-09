## ADDED Requirements

### Requirement: Query embedding consistency
The retrieval service SHALL embed every query using the same models and parameters as ingestion: dense `gemini-embedding-2` at 768 dimensions (Cosine) and sparse `Qdrant/bm25` via `EmbeddingService`.

#### Scenario: Dense and sparse vectors generated
- **WHEN** an authenticated caller submits a retrieval query
- **THEN** the service MUST produce one dense vector (768d) and one sparse vector (indices + values) before calling Qdrant

#### Scenario: Embedding failure blocks retrieval
- **WHEN** dense or sparse embedding fails or times out
- **THEN** the service MUST return an error response and MUST NOT call Qdrant with invalid vectors

### Requirement: Hybrid search with RRF fusion and over-fetch
The retrieval service SHALL perform hybrid search (RRF fusion) against Qdrant and over-fetch candidates before authorization filtering.

#### Scenario: Over-fetch applied at Qdrant layer
- **WHEN** the caller requests `top_k` results
- **THEN** the service MUST query Qdrant with `limit = top_k * OVERFETCH_MULTIPLIER` (default multiplier = 3)

#### Scenario: Qdrant unavailable
- **WHEN** Qdrant returns an error or times out
- **THEN** the service MUST return a clear error response and MUST NOT crash

### Requirement: Permission-scoped candidate retrieval (document allowlist push-down)
The retrieval service SHALL push the caller's authorized document set into the Qdrant query as a `must` filter on `document_id`, so that hybrid search ranks candidates **only within** the documents the caller may access. Over-fetch (multiplier) is a recall buffer **within** this authorized set, NOT the mechanism that decides authorization.

Rationale: without this push-down, Qdrant returns the globally most-similar chunks across every role-tagged document, and the PostgreSQL re-check can deny all of them when the caller's authorized documents are a minority of the role-tagged corpus — yielding zero results for a query that the authorized documents can answer. The `RetrievalContract` allowlist is the source of this filter; the PostgreSQL batch re-check remains the final authorization gate.

#### Scenario: Search confined to authorized documents
- **WHEN** the caller's contract resolves a non-empty `allowed_document_ids` set
- **THEN** the service MUST include a Qdrant `must` filter matching `document_id` against that set, so no chunk outside the authorized documents can become a candidate

#### Scenario: Authorized documents are a minority of the role-tagged corpus
- **WHEN** the caller is authorized for a small subset of documents but many other documents share the caller's `role_allowed` tag
- **THEN** the service MUST still surface candidates from the authorized subset (the allowlist filter prevents unauthorized-but-similar chunks from crowding out authorized chunks), and MUST NOT return an empty result solely because over-fetch did not reach the authorized documents

#### Scenario: Empty authorized set short-circuits search
- **WHEN** the caller's contract resolves an empty `allowed_document_ids` set
- **THEN** the service MUST NOT call Qdrant for ranking and MUST return `{ chunks: [], total: 0 }`

### Requirement: Temporal and status filtering at vector layer
The retrieval service SHALL exclude inactive or not-yet-effective chunks via Qdrant payload filters (`is_active`, `effective_date <= now`).

#### Scenario: Inactive chunk excluded
- **WHEN** a Qdrant point has `is_active = false`
- **THEN** that chunk MUST NOT be a candidate

#### Scenario: Future-effective document excluded
- **WHEN** a Qdrant point has `effective_date` after the current time
- **THEN** that chunk MUST NOT be a candidate

### Requirement: Mandatory pipeline order
The retrieval service SHALL execute pipeline steps in this fixed order: **Qdrant hybrid search → PostgreSQL batch re-check → Reranker → Score normalization → Return**.

#### Scenario: Reranker runs only after PostgreSQL approval
- **WHEN** Qdrant returns candidate chunks
- **THEN** the service MUST complete PostgreSQL authorization filtering before invoking any reranker (including third-party APIs)

#### Scenario: Cohere never receives unauthorized content
- **WHEN** `RETRIEVAL_RERANKER=cohere`
- **THEN** the service MUST send to Cohere only chunk content that has already passed PostgreSQL re-check

### Requirement: Two-tier authorization with batch PostgreSQL re-check
The retrieval service SHALL enforce Qdrant `role_allowed` filter and PostgreSQL batch re-check (`document_permissions`, `deleted_at`) before reranking and before returning chunks.

#### Scenario: Qdrant role filter applied
- **WHEN** a user with role `analyst` submits a query
- **THEN** the service MUST pass the user's roles to Qdrant hybrid search

#### Scenario: Batch authorization query (no N+1)
- **WHEN** Qdrant returns N candidate chunks
- **THEN** the service MUST authorize them using a single batch query with `document_id IN (...)` against `document_permissions` and `documents.deleted_at`, and MUST NOT issue one authorization query per chunk

#### Scenario: Stale Qdrant payload blocked by PostgreSQL
- **WHEN** a chunk appears in Qdrant but the user's role is no longer in `document_permissions`
- **THEN** the service MUST exclude that chunk before reranking and response assembly

#### Scenario: Soft-deleted document excluded
- **WHEN** a chunk references a document with non-null `deleted_at`
- **THEN** the service MUST exclude that chunk before reranking and response assembly

### Requirement: Sufficient results after authorization filtering
The retrieval service SHALL return up to `top_k` authorized chunks after PostgreSQL filtering, using over-fetch to compensate for denied candidates.

#### Scenario: Enough chunks after PG filter
- **WHEN** at least `top_k` chunks pass PostgreSQL re-check
- **THEN** the service MUST return exactly `top_k` chunks (or fewer if rerank/cutoff applies)

#### Scenario: Insufficient chunks after PG filter
- **WHEN** fewer than `top_k` chunks pass PostgreSQL re-check despite over-fetch
- **THEN** the service MUST return all authorized chunks found and MUST NOT fabricate content

### Requirement: Pluggable reranking with fail-open
The retrieval service SHALL support `RETRIEVAL_RERANKER=bge|cohere|none` (default BGE self-host) on PostgreSQL-approved candidates only.

#### Scenario: Successful rerank
- **WHEN** reranker succeeds on approved candidates
- **THEN** the service MUST return chunks ordered by reranker score with `is_fallback = false`

#### Scenario: Reranker failure fail-open
- **WHEN** the configured reranker errors or times out
- **THEN** the service MUST return chunks in original RRF order, MUST set `is_fallback = true` on all returned chunks, and MUST NOT fail the entire retrieval request

#### Scenario: Reranker disabled
- **WHEN** `RETRIEVAL_RERANKER=none`
- **THEN** the service MUST return chunks in RRF order with `is_fallback = false`

### Requirement: Normalized score contract
Every returned chunk MUST include `normalized_score` (float 0.0–1.0) on a consistent scale regardless of whether scores originate from reranker or RRF fallback.

#### Scenario: Reranker score normalized
- **WHEN** reranker produces raw scores
- **THEN** the service MUST map them to `normalized_score` in range 0.0–1.0 before returning

#### Scenario: RRF fallback score normalized
- **WHEN** `is_fallback = true` after reranker failure
- **THEN** the service MUST derive `normalized_score` from RRF rank position (not raw RRF values) so downstream consumers can apply confidence thresholds consistently

### Requirement: Raw chunk response contract
The retrieval service SHALL return raw ranked chunks with structured metadata and MUST NOT generate natural-language answers.

#### Scenario: Chunk response fields
- **WHEN** retrieval succeeds
- **THEN** each chunk in the response MUST include at minimum: `chunk_id`, `document_id`, `content`, `page_number`, `normalized_score`, `is_fallback`, `citation` metadata, and `evidence` metadata sourced from PostgreSQL where available

#### Scenario: No answer generation
- **WHEN** the retrieve API is called
- **THEN** the service MUST NOT invoke an LLM or return an `answer` field

### Requirement: Authoritative citation and evidence from database
Citation and evidence metadata MUST be resolved from PostgreSQL (`document_citations`, `document_evidence`), not from Qdrant payload alone.

#### Scenario: DB-sourced citation metadata
- **WHEN** authorized chunks are returned
- **THEN** citation/evidence fields MUST be enriched from the database where records exist

### Requirement: Retrieve API surface
The system SHALL expose an authenticated backend API that accepts a query and `top_k`, and returns ranked raw chunks.

#### Scenario: Successful retrieve response
- **WHEN** an authenticated caller invokes the retrieve API with a valid query
- **THEN** the system MUST return `{ chunks: [...], total: N, query: "..." }` with no natural-language answer

#### Scenario: Unauthorized caller rejected
- **WHEN** an unauthenticated caller invokes the retrieve API
- **THEN** the system MUST return `401 Unauthorized`

### Requirement: No-result handling
The retrieval service SHALL return an empty chunk list when no authorized, temporally valid chunks match.

#### Scenario: Zero authorized matches
- **WHEN** hybrid search and authorization produce zero eligible chunks
- **THEN** the service MUST return `{ chunks: [], total: 0 }` and MUST NOT fabricate chunks

### Requirement: Retrieval audit logging
The retrieval service SHALL log each query with user id, query text, returned chunk ids, PG deny count, reranker used, `is_fallback` flag, and latency.

#### Scenario: Retrieve query audited
- **WHEN** a retrieval query completes
- **THEN** the service MUST write an audit log entry with user id, query text, chunk ids returned, and `is_fallback` value

### Requirement: Zero unauthorized leakage (evaluation gate)
The retrieval service MUST never return chunks from documents the caller is not authorized to access, including when Qdrant payload is stale.

#### Scenario: Forbidden document never returned
- **WHEN** a user without permission queries content known to exist in a restricted document
- **THEN** the service MUST return zero chunks from that document

#### Scenario: Leak rate is measurable
- **WHEN** the retrieval evaluation suite runs RBAC negative test cases from `eval/retrieval/golden_retrieval.jsonl`
- **THEN** unauthorized document leakage rate MUST be 0%

### Requirement: Offline-evaluable result contract
The retrieval service SHALL return stable, machine-readable fields on every chunk sufficient for offline quality measurement without UI or LLM involvement.

#### Scenario: Eval-required fields present
- **WHEN** the retrieve API returns chunks
- **THEN** each chunk MUST include `document_id`, `chunk_id`, `normalized_score`, and `is_fallback` so an offline harness can compute ranking metrics against a labeled golden set

### Requirement: Evaluation regression reference
Retrieval quality thresholds and methodology are defined in `eval/retrieval/` (not in this spec). The project MUST maintain an automated evaluation suite that validates behavior against that plan before release.

#### Scenario: Eval plan is the source of thresholds
- **WHEN** a release gate checks retrieval quality
- **THEN** pass/fail MUST be determined by `eval/retrieval/thresholds.yaml` and the harness documented in `eval/retrieval/README.md`
