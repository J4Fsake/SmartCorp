## 1. OpenSpec alignment

- [x] 1.1 Review hardened specs (document-retrieval, rag-chat, chatbot-ui) against comment.md gaps — confirm all 7 gaps addressed
- [x] 1.2 Confirm design.md open questions are closed (D2: no content_search field; D8: grade language heuristic documented)
- [x] 1.3 User approves hardened specs with **Go!**

## 2. Embedding factory and sparse symmetry (ADR-0010)

- [x] 2.1 Add `SPARSE_EMBEDDING_MODEL` and `EMBEDDING_MAX_CHARS` (default `8000`) to `server/app/core/config.py`
- [x] 2.2 Create `server/app/services/embedding_factory.py` with lazy singleton sparse model and `build_embedding_service()`
- [x] 2.3 Wire `retrieval.py` and `chatbot.py` to use `build_embedding_service()` (remove `_sparse_model=None`)
- [x] 2.4 Update `ingestion_tasks.py` to use the same factory
- [x] 2.5 Add tests asserting non-empty sparse vectors at query time in `test_retrieve_api.py` / `test_retrieval_reranker.py`
- [x] 2.6 Deploy checklist: verify `SPARSE_EMBEDDING_MODEL` matches between API and Celery worker processes (via health check response field)

## 3. Vietnamese text normalization (ADR-0011)

- [x] 3.1 Create `server/app/helpers/text_normalize.py` (`normalize_for_dense`, `normalize_for_sparse`) with NFC-first truncation at `EMBEDDING_MAX_CHARS`
- [x] 3.2 Apply **asymmetric** normalization in `RetrievalService.search()`: `dense_input = normalize_for_dense(Q)`, `sparse_input = normalize_for_sparse(Q)`, reranker receives `normalize_for_dense(Q)`
- [x] 3.3 Apply asymmetric normalization in `ingestion_service.py` embed path: separate `dense_inputs[]` and `sparse_inputs[]` arrays; preserve original `content` and `content_hash` (hash from original, not normalized)
- [x] 3.4 Add unit tests: `normalize_for_sparse("nghỉ phép") == normalize_for_sparse("nghi phep")`; `normalize_for_dense("nghỉ phép")` retains diacritics; `normalize_for_sparse("annual leave policy")` unchanged vs dense; truncation after NFC
- [x] 3.5 Add golden recall integration test fixtures (`server/app/tests/fixtures/vi_retrieval_golden.json`, `en_retrieval_golden.json`) for both `RETRIEVAL_RERANKER=bge` and `RETRIEVAL_RERANKER=none`
- [x] 3.6 Document and execute re-ingest runbook for all `ready` documents; log `reingest_pending_count` metric

## 4. RAG orchestration fixes (ADR-0012)

- [x] 4.1 Update `CHATBOT_CONTEXTUALIZE_PROMPT` to bilingual framing + preserve user language (`vi`/`en`/`mixed`); add `CHATBOT_REWRITE_PROMPT` language-preservation rule
- [x] 4.2 Fix `_retrieval` query resolution: `rewritten_query` → `contextualized_query` → fallbacks; write resolved query to `answer_metadata["retrieval_query_used"]` instead of `current_query`
- [x] 4.3 Add separate `VI_NOISE_MARKERS` entries to `REWRITE_MARKERS` AND separate `VI_AMBIGUOUS_MARKERS` constant in `langgraph_flow.py` — document both constants with purpose comment to prevent merge
- [x] 4.4 Language-aware rewrite fallback suffix in `_rewrite`; guard against empty/identity rewrite (append suffix if LLM returns blank or unchanged string)
- [x] 4.5 Update `_grade`: full state machine per spec table (raw rerank / normalized / fallback paths); apply `CONFIDENCE_THRESHOLD_VI` via `resolve_grade_language()` helper that evaluates active retrieval query, not static `contextualized_query`
- [x] 4.6 Add `CONFIDENCE_THRESHOLD_VI` to config; lower `CONFIDENCE_THRESHOLD_FALLBACK` default to `0.60`
- [x] 4.7 Log `language_resolution_method` (`router`|`heuristic`|`default`) in `answer_metadata`; propagate `language` to answer prompt
- [x] 4.8 Reconcile `ChatbotFlowBuilder._rewrite` vs `langgraph_flow.rewrite_query_node` — extract shared helper or mark stub as deprecated
- [x] 4.9 Update `test_contextualize_query.py` (VI + EN follow-ups preserve language); add grade language heuristic tests (`language=unknown` + VI query → VI threshold); add grade-retry resolution test (rewritten_query used on N>1); add EN threshold regression test (`language=en` → `CONFIDENCE_THRESHOLD`)

## 5. Stream partial_success UX

- [x] 5.1 Classify stream errors in `chatbot.py` `_stream_answer` → `LLM_QUOTA_EXHAUSTED`, `LLM_STREAM_TIMEOUT`, `LLM_GENERATION_FAILED`; ensure `done` always follows `error`
- [x] 5.2 Add `NETWORK_INTERRUPTED` client-side error in `chat-api.ts` catch block
- [x] 5.3 Implement locale-aware i18n keys (`stream.error.*`, `abstain.*`) in `ChatMessage.tsx` — VI + EN for all 4 error codes; migrate hardcoded `ABSTAIN_COPY` to i18n keys
- [x] 5.4 Visual distinction: neutral indicator for `abstain`; amber for `partial_success`
- [x] 5.5 Add chatbot API tests: mock each exception type → assert correct `error.code` in SSE output
- [x] 5.6 Add UI snapshot tests: each `error.code` → correct locale string (VI and EN)

## 6. Verification and close-out

- [x] 6.1 Run targeted pytest suite (retrieval, contextualize, chatbot flow, chatbot API)
- [x] 6.2 Manual smoke: VI direct query + VI follow-up; EN direct query + EN follow-up; stream interrupt recovery
- [x] 6.3 `/opsx:verify fix-vietnamese-retrieval`
- [x] 6.4 `/opsx:archive fix-vietnamese-retrieval` after user sign-off
