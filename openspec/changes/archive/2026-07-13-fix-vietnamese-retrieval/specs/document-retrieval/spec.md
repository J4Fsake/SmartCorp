## ADDED Requirements

### Requirement: Query embedding symmetry with ingestion
The retrieval service SHALL embed every query using the same models and parameters as ingestion: dense `gemini-embedding-2` at 768 dimensions and sparse `Qdrant/bm25` via a shared `EmbeddingService` factory that loads the sparse model (MUST NOT pass `_sparse_model=None` at query time). All call sites that invoke `embed_sparse` — `ingestion_tasks.py`, `ingestion_service.py`, `retrieval` router, and chatbot router — MUST obtain their `EmbeddingService` via `build_embedding_service()` from `embedding_factory.py`.

#### Scenario: Dense and sparse vectors generated at query time
- **WHEN** an authenticated caller submits a retrieval query via `POST /api/retrieve` or the chatbot retrieval node
- **THEN** the service MUST produce one dense vector (768d) and one sparse vector with non-empty indices and values (for non-empty query text) before calling Qdrant hybrid search

#### Scenario: Shared sparse model factory
- **WHEN** the API process handles multiple retrieval requests
- **THEN** the service MUST reuse a process-scoped sparse embedding model instance (singleton) rather than instantiating per request

#### Scenario: Celery worker uses same factory as API
- **WHEN** an ingestion Celery worker embeds document chunks
- **THEN** the worker MUST obtain `EmbeddingService` via the same `build_embedding_service()` factory used by API processes

#### Scenario: Embedding failure blocks retrieval
- **WHEN** dense or sparse embedding fails or times out
- **THEN** the service MUST return error code `EMBEDDING_ERROR` and MUST NOT call Qdrant with invalid or empty sparse vectors when the query text is non-empty

### Requirement: Per-leg text normalization before embedding
The retrieval and ingestion pipelines SHALL apply **asymmetric normalization** per embedding leg using shared helper functions from `server/app/helpers/text_normalize.py`:

- **Dense leg** (`normalize_for_dense`): Unicode NFC + whitespace collapse. Vietnamese diacritics are **preserved**.
- **Sparse leg** (`normalize_for_sparse`): Unicode NFC + Vietnamese diacritic folding to ASCII. Both accented and unaccented forms reduce to the same token.

Dense and sparse embed inputs MUST be derived independently from the same source text — they MUST NOT share a single pre-normalized string. The original chunk `content` in Qdrant payload MUST remain the original parsed text, unchanged by either normalization function, for display and citation purposes. `content_hash` SHALL be computed from the **original parsed chunk text**, not from either normalized embed input; re-ingesting an unchanged source document MUST NOT change its `content_hash`.

#### Scenario: Ingestion uses distinct inputs per leg
- **WHEN** a document chunk is embedded during ingestion
- **THEN** the ingestion service MUST compute `dense_input = normalize_for_dense(chunk.text)` and `sparse_input = normalize_for_sparse(chunk.text)` as separate strings
- **AND** MUST call `embed_dense([dense_input])` and `embed_sparse([sparse_input])` with their respective inputs
- **AND** MUST store `chunk.text` (original) in the Qdrant payload `content` field, not the normalized form

#### Scenario: Query uses distinct inputs per leg
- **WHEN** `RetrievalService.search()` receives query string `Q`
- **THEN** the service MUST compute `dense_input = normalize_for_dense(Q)` and `sparse_input = normalize_for_sparse(Q)` independently
- **AND** MUST call `embed_dense` with `dense_input` and `embed_sparse` with `sparse_input`

#### Scenario: Dense leg preserves diacritics
- **WHEN** `normalize_for_dense("nghỉ phép")` is called
- **THEN** the output MUST retain Vietnamese diacritics (must NOT be ASCII-folded)

#### Scenario: Sparse leg folds diacritics to comparable ASCII
- **WHEN** `normalize_for_sparse("nghỉ phép")` and `normalize_for_sparse("nghi phep")` are each called
- **THEN** both MUST produce the same output string

#### Scenario: Reranker receives normalize_for_dense output
- **WHEN** `RetrievalService.search()` calls the BGE reranker
- **THEN** the reranker MUST receive `normalize_for_dense(Q)` as the query string — the same input used for dense embedding — NOT the raw query and NOT the sparse-folded form
- **RATIONALE** Reranker compares query against displayed `content` (has diacritics); using sparse-folded query degrades cross-lingual matching

### Requirement: Query normalization edge cases
The normalization helper and retrieval service SHALL handle boundary inputs consistently before embedding.

#### Scenario: Whitespace-only query is rejected before embed
- **WHEN** the query string after `strip()` is empty or consists only of whitespace
- **THEN** the service MUST NOT call any embed function
- **AND** MUST return empty retrieval results (not `EMBEDDING_ERROR`)

#### Scenario: Long query truncated after NFC normalization
- **WHEN** the NFC-normalized query length exceeds `EMBEDDING_MAX_CHARS` (config, default `8000` characters)
- **THEN** the service MUST truncate **after** NFC normalization (not before), removing from the tail
- **RATIONALE** NFC composition can reduce codepoint count for multi-codepoint Vietnamese sequences; truncating before NFC risks cutting mid-character or producing a different effective length than expected
- **AND** truncation MUST be applied to both `dense_input` and `sparse_input` derivations

#### Scenario: Mixed VI-EN query normalizes VI portion only on sparse leg
- **WHEN** a query contains both Vietnamese tokens (e.g., `nghỉ phép`) and ASCII/EN tokens (e.g., `HR policy`)
- **THEN** `normalize_for_sparse` MUST fold the Vietnamese portion to ASCII while leaving ASCII tokens unchanged

#### Scenario: Pure English text unchanged on sparse leg
- **WHEN** `normalize_for_sparse("annual leave policy")` is called
- **THEN** the output MUST equal `normalize_for_dense("annual leave policy")` (NFC + whitespace collapse only; no diacritic folding applied to ASCII text)

#### Scenario: Bilingual document chunk normalizes per language portion
- **WHEN** a chunk `content` contains both Vietnamese and English text (e.g., `"Chính sách nghỉ phép / Annual leave policy"`)
- **THEN** ingestion MUST apply `normalize_for_sparse` folding only to Vietnamese characters while preserving English tokens unchanged in the sparse embed input
- **AND** MUST store the original bilingual `content` in the Qdrant payload unchanged

### Requirement: Golden recall acceptance criteria
The hybrid retrieval pipeline, after re-ingest, SHALL meet language-specific recall criteria without regressing the English retrieval path.

#### Scenario: Diacritic-insensitive sparse recall — Vietnamese — BGE reranker active
- **GIVEN** a re-ingested fixture chunk whose `content` contains `nghỉ phép`, accessible to the test user, with `RETRIEVAL_RERANKER=bge`
- **WHEN** authenticated hybrid query is `nghi phep`
- **THEN** top-5 results MUST include the fixture chunk (verified by `chunk_id`)

#### Scenario: Diacritic-insensitive sparse recall — Vietnamese — reranker disabled
- **GIVEN** the same re-ingested fixture chunk, with `RETRIEVAL_RERANKER=none`
- **WHEN** authenticated hybrid query is `nghi phep`
- **THEN** top-5 results MUST include the fixture chunk
- **NOTE** Confidence thresholds differ between reranker configs per ADR-0004/0012; test must pass under both to confirm sparse recall is not reranker-dependent

#### Scenario: English recall regression guard — BGE reranker active
- **GIVEN** a re-ingested fixture chunk whose `content` contains `annual leave policy`, accessible to the test user, with `RETRIEVAL_RERANKER=bge`
- **WHEN** authenticated hybrid query is `annual leave policy`
- **THEN** top-5 results MUST include the fixture chunk (verified by `chunk_id`)

#### Scenario: English recall regression guard — reranker disabled
- **GIVEN** the same English fixture chunk, with `RETRIEVAL_RERANKER=none`
- **WHEN** authenticated hybrid query is `annual leave policy`
- **THEN** top-5 results MUST include the fixture chunk

### Requirement: Re-ingest required after normalization deploy
Deploying this normalization change to an environment with existing indexed documents creates a **partial corpus state** where some docs have normalized vectors and others do not.

#### Scenario: Re-ingest required before accepting golden recall test
- **WHEN** this normalization behavior is deployed to an environment with existing indexed documents
- **THEN** operators MUST re-ingest all documents with `status=ready` so sparse and dense vectors reflect the new normalization contract before golden recall criteria are assessed

#### Scenario: Partial corpus degraded recall is expected and observable
- **WHEN** corpus is partially re-ingested (some docs have new vectors, some have old)
- **THEN** queries using the new normalization MAY miss chunks from documents not yet re-ingested on the sparse leg
- **AND** the system MUST log `reingest_pending_count` or equivalent metric so operators can track re-ingest completion percentage

### Requirement: Sparse embedding model configuration
The system SHALL expose `SPARSE_EMBEDDING_MODEL` (default `Qdrant/bm25`) in application settings and use it consistently for ingestion tasks and query-time retrieval.

#### Scenario: Config override
- **WHEN** `SPARSE_EMBEDDING_MODEL` is set in environment
- **THEN** both ingestion workers and API retrieval MUST use that model name for sparse embedding

#### Scenario: Startup health exposes sparse model name
- **WHEN** the API process starts or a health check is performed
- **THEN** the response MUST include the configured `sparse_embedding_model` name so that API and worker config parity can be verified at deploy time
- **NOTE** This is a response field only — not a new Qdrant payload field (non-goal: no new Qdrant payload index)

## Known Limitations (document-retrieval)

- **Homophone collision on sparse leg:** Vietnamese diacritic folding causes semantically distinct words that are identical without diacritics (e.g., `da`/`đá`/`đã`) to match on the sparse leg. The dense leg (which preserves diacritics) is responsible for disambiguating homophones at rerank time. This is an accepted trade-off per ADR-0011.
- **Partial re-ingest window:** Between deploy and full re-ingest completion, sparse recall for Vietnamese no-diacritic queries will be inconsistent. Dense recall is unaffected (dense vectors were always produced). Track via `reingest_pending_count`.
- **Marker list coverage:** `normalize_for_sparse` covers all Unicode Vietnamese diacritics via systematic fold rules, not a word list. Re-ingest coverage, not marker coverage, is the limiting factor for sparse recall breadth.
- **Cross-language retrieval:** Query and document in different languages (e.g., EN query against VI document) is best-effort via the dense embedding leg only; this change does not add translation or language-filtered retrieval. Sparse BM25 matching requires lexical overlap in the normalized form.
