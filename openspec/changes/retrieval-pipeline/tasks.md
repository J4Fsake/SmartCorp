## 1. Configuration and shared contracts

- [x] 1.1 Add retrieval/RAG settings to `server/app/core/config.py`: `RETRIEVAL_RERANKER` (`bge|cohere|none`, default `bge`), `OVERFETCH_MULTIPLIER` (default `3`), `RERANK_K` (default `30`), `MAX_CONTEXT_TOKENS` (default `30000`), `CONFIDENCE_THRESHOLD`, `CONFIDENCE_THRESHOLD_FALLBACK`, and reranker timeout values
- [x] 1.2 Define Pydantic request/response schemas for retrieve and chat status contracts (`chunks`, `normalized_score`, `is_fallback`, `partial_success`, `abstain`, `clarify`) in a shared module (e.g. `server/app/schemas/retrieval.py`)
- [x] 1.3 Document new env vars in `.env.example` (or project env docs) with safe defaults and rollback notes (`RETRIEVAL_RERANKER=none`)

## 2. Retrieval pipeline refactor (`RetrievalService`)

- [x] 2.1 Refactor `server/app/core/retrieval.py` to apply over-fetch at Qdrant (`limit = top_k * OVERFETCH_MULTIPLIER`) while preserving dense/sparse embedding via `EmbeddingService`
- [x] 2.2 Replace per-chunk authorization checks with a single batch PostgreSQL re-check (`document_id IN (...)`, `document_permissions`, `documents.deleted_at IS NULL`) that runs immediately after Qdrant returns candidates
- [x] 2.3 Enforce fixed pipeline order in code: Qdrant hybrid search → PG batch re-check → reranker → score normalization → response assembly (no reranker call before PG approval)
- [x] 2.4 Preserve temporal/status filtering (`is_active`, `effective_date`) and Qdrant `role_allowed` filter; return up to `top_k` authorized chunks without fabricating results when PG filter leaves fewer matches; log `pg_deny_count` per query so the deny rate is observable and `OVERFETCH_MULTIPLIER` can be tuned when deny rate is consistently high
- [x] 2.6 **(Re-opened 2026-06-12)** Push the caller's `contract.allowed_document_ids` into Qdrant `hybrid_search` as a `must` filter on `document_id` (payload key `citation.document_id`), so search ranks candidates only within authorized documents. Thread the allowlist through `RetrievalService.search` → `QdrantService.hybrid_search` → `HybridSearchRequest` → `QdrantAPI.hybrid_search`. Root cause: without push-down, Qdrant returns globally-similar chunks and PG re-check denied all 20 (`pg_deny_count=20`, `chunks=[]`) when authorized docs were a minority of the role-tagged corpus. Add a regression test for the minority-authorized-set edge case.
- [x] 2.5 Add structured error handling for embedding and Qdrant failures (clear API error, no partial chunk payload)

## 3. Pluggable reranker layer

- [x] 3.1 Create `Reranker` interface and factory in `server/app/services/reranker/` with implementations: `none` (RRF passthrough), `bge` (self-host default), `cohere` (opt-in third-party); configure a per-process concurrency semaphore (e.g. `RERANKER_MAX_CONCURRENCY`, default `2`) and a hard timeout (`RERANKER_TIMEOUT_SECONDS`) so concurrent requests cannot saturate the CPU when BGE runs in-process
- [x] 3.2 Implement fail-open behavior: reranker error/timeout keeps original RRF order and sets `is_fallback=true` on all returned chunks without failing the retrieve request
- [x] 3.3 Cap rerank input to `RERANK_K` PG-approved candidates, then cut to caller `top_k` after rerank/normalization
- [x] 3.4 Add unit tests proving Cohere/BGE rerankers are never invoked before PG batch re-check completes

## 4. Score normalization and raw chunk response

- [x] 4.1 Implement score normalization helpers: for reranker scores use min-max over the returned candidate set; for RRF fallback use **rank-based formula** `1 - (rank - 1) / max(N - 1, 1)` (rank 1 → 1.0, rank N → 0.0) — do NOT apply min-max scaling to raw RRF scores since RRF values have no stable upper bound and would distort confidence thresholds on small batches
- [x] 4.2 Extend retrieval result/chunk model to include required fields: `chunk_id`, `document_id`, `content`, `page_number`, `normalized_score`, `is_fallback`
- [x] 4.3 Ensure retrieve path does not invoke LLM or return an `answer` field (raw chunks only)

## 5. Citation and evidence enrichment from PostgreSQL

- [x] 5.1 Enrich authorized chunks with citation/evidence metadata from PostgreSQL (`document_citations`, `document_evidence`) using existing accessors (`get_document_citations`, `get_document_evidence`) rather than Qdrant payload alone
- [x] 5.2 Batch-load citation/evidence for returned `document_id`/`chunk_id` sets to avoid N+1 queries in the retrieve response path

## 6. Retrieve API surface (`document-retrieval`)

- [x] 6.1 Add authenticated `POST /api/retrieve` (or equivalent router module) accepting `query` and `top_k`, wired to refactored `RetrievalService`
- [x] 6.2 Return `{ chunks: [...], total: N, query: "..." }` on success and `{ chunks: [], total: 0 }` for zero authorized matches
- [x] 6.3 Return `401 Unauthorized` for unauthenticated callers and consistent error schema for dependency failures
- [x] 6.4 Add API tests covering success, empty result, auth rejection, and `is_fallback` behavior when reranker is forced to fail

## 7. RAG orchestration updates (`rag-chat`)

- [x] 7.1 Update `ChatbotFlowBuilder` / LangGraph nodes to consume refactored retrieval output (`normalized_score`, `is_fallback`) instead of legacy score fields
- [x] 7.2 Wire follow-up rewriting through existing prompts (`chatbot_rewrite`, `chatbot_router`, `chatbot_clarify`) and return `status: "clarify"` without retrieval when router marks query ambiguous
- [x] 7.3 Implement confidence gating using `CONFIDENCE_THRESHOLD` and `CONFIDENCE_THRESHOLD_FALLBACK` for `status: "abstain"` (`low_confidence`, `no_context`)
- [x] 7.4 Implement context truncation: iterate chunks by descending `normalized_score`, accumulate token count using the **Gemini API `count_tokens` endpoint** (or a character-based approximation calibrated against Gemini tokenizer — do NOT use `tiktoken` which counts OpenAI tokens) until `MAX_CONTEXT_TOKENS` budget is reached; if the top-ranked chunk alone exceeds `MAX_CONTEXT_TOKENS`, hard-truncate it at the nearest sentence boundary within budget and include it (never skip the top chunk silently, never return empty context when a chunk is available)
- [x] 7.5 Update answer generation to use `gemini-3.5-flash`, wrap chunks in explicit `<context>` delimiters, and enforce `[n]` inline markers plus structured `citations[]` response schema
- [x] 7.6 Implement `status: "partial_success"` when retrieval succeeds but LLM generation fails (`answer: null`, `partial_success: true`, `retrieved_chunks`, `error`)
- [x] 7.7 Add optional SSE token streaming on chat generate step when `stream=true` (backend contract only)

## 8. Chat API contract alignment

- [x] 8.1 Align `POST /chatbot/ask` (or `/api/chat`) response schema with rag-chat status contract: `success`, `abstain`, `clarify`, `partial_success`, `error`
- [x] 8.2 Persist thread/message history using existing messages/threads models; create `thread_id` when omitted and append follow-ups to existing threads
- [x] 8.3 Update `server/app/tests/test_chatbot_api.py` and `test_chatbot_flow.py` for new status paths and citation schema fields (`snippet`, `source_title`)

## 9. Audit logging

- [x] 9.1 Add retrieval audit log entry on each query: user id, query text, returned chunk ids, PG deny count, reranker config, `is_fallback`, latency (no rewritten query at retrieval layer); chunk ids logged MUST be the post-PG-approved set only — never log chunk ids sourced directly from Qdrant payload before authorization is confirmed
- [x] 9.2 Add chat audit log entry: user id, original message, rewritten retrieval query, thread id, status, citation document/chunk ids, latency
- [x] 9.3 Decide and implement v1 sink (structured app log vs dedicated table) per design open question, with fields sufficient for later observability

## 10. Retrieval evaluation harness

- [x] 10.1 Implement `eval/retrieval/run_eval.py` harness that loads `golden_retrieval.jsonl`, invokes `RetrievalService`/retrieve API per-case `role`, and computes recall@k, MRR, nDCG@k, `unauthorized_leak_rate`
- [x] 10.2 Wire harness to read pass/fail gates from `eval/retrieval/thresholds.yaml` and exit non-zero on failure (CI-ready)
- [x] 10.3 Expand `golden_retrieval.jsonl` toward v1 target (≥30 cases: 20 positive + 10 negative RBAC) with real document/chunk UUIDs from indexed corpus
- [x] 10.4 Run baseline eval for `RETRIEVAL_RERANKER=none|bge|cohere` and record `is_fallback` rate; tune draft thresholds in `thresholds.yaml` and document chosen `CONFIDENCE_THRESHOLD` values in config defaults

## 11. Integration verification

- [x] 11.1 Add focused unit tests for over-fetch, batch PG re-check, score normalization, and zero-leak RBAC negative cases
- [x] 11.2 Add security integration test for pipeline order: use HTTP-level interception (e.g. `responses` or `httpretty`) to capture the actual network payload sent to the Cohere API endpoint and assert that every `document_id` present in the intercepted request has already been confirmed authorized by the PostgreSQL batch query — a Python-layer mock is insufficient here because it cannot detect race conditions or authorization bypasses in async flows
- [x] 11.3 Define and run a load test (Locust or k6) against a seeded database of ≥50k vectors with 20 concurrent users; acceptance gate: p95 latency for `POST /api/retrieve` < 1.5s, `POST /chatbot/ask` < 5s E2E backend; if CI environment cannot meet the vector count, document the shortfall and file a follow-up performance issue — do not accept a single-threaded local timing as a substitute
