## 1. Schema & migration

- [x] 1.1 Add `title` column (nullable `String`) to `Thread` model ([server/app/model/thread.py](server/app/model/thread.py))
- [x] 1.2 Create `MessageCitation` model `server/app/model/message_citation.py`: `id` UUID PK, `message_id` UUID FK→`messages.id` `ON DELETE CASCADE`, `document_id` UUID (plain value, NO FK cascade to documents), `document_version_id` String nullable, `chunk_id` String, `block_id` String nullable, `citation_no` Integer, `page_number` Integer nullable, `source_title` String nullable, `snippet` Text nullable, `is_orphaned` Boolean default false, `created_at` timestamptz
- [x] 1.3 Add relationship `Message.citations` (cascade delete-orphan) and back-populate
- [x] 1.4 Alembic migration: add `threads.title`, create `message_citations`; index `message_citations(document_id)` for bulk orphan-marking; index `message_citations(message_id)` for GET thread citation loading; index `threads(user_id, updated_at DESC)` for sidebar listing
- [x] 1.5 Add `CONVERSATION_HISTORY_TURNS` (default 5) and `CONTEXTUALIZE_TIMEOUT_MS` to `server/app/core/config.py` and document in `.env.example`
- [x] 1.6 Sync `docs/database_overall_v2.md` to reflect the new `threads.title` column and `message_citations` table (already updated in this change — verify it matches the final migration after implementation)

## 2. Contextualize-query step (follow-up rewriting with history)

- [x] 2.1 Add a `contextualize_query` node placed BEFORE the intent router (graph order `AUTH → CONTEXTUALIZE_QUERY → INTENT_ROUTER → {CLARIFY | RETRIEVAL | FALLBACK}`); the node both resolves follow-ups into a standalone query AND cleans typos/noise in one LLM call. Router MUST consume `contextualized_query` (D1, review 1.1 + P1-3)
- [x] 2.1b Deprecate the router REWRITE route (review 1.3 — P0): `router_node` MUST stop emitting `QueryAction.REWRITE` → `REWRITE_QUERY` ([langgraph_flow.py:343-349](server/app/core/langgraph_flow.py#L343-L349)) — map the noisy case to RETRIEVAL since contextualize already cleaned typos, or drop the action from the router decision; remove the `INTENT_ROUTER → REWRITE_QUERY` edge from the graph builder ([chatbot_flow.py:49-58](server/app/core/chatbot_flow.py#L49-L58)); keep ONLY the `GRADE → REWRITE_QUERY` (grade-retry) edge
- [x] 2.2 Add state fields `original_query` / `contextualized_query` / `rewritten_query` (D1b). Wire end-to-end:
  - Router node MUST consume `contextualized_query` (not raw message)
  - Retrieval MUST read `contextualized_query` — currently reads `active_query || current_query` at [chatbot_flow.py:95](server/app/core/chatbot_flow.py#L95); update the source field
  - Clarify node MUST read `contextualized_query` — currently reads `active_query || current_query` at [langgraph_flow.py:372](server/app/core/langgraph_flow.py#L372) (review 2.8)
  - Grade-retry rewrite MUST read `contextualized_query` and write only `rewritten_query`; it MUST NOT overwrite `current_query`/`active_query`/`original_query` as the current code does at [chatbot_flow.py:205-207](server/app/core/chatbot_flow.py#L205-L207) and [langgraph_flow.py:494-496](server/app/core/langgraph_flow.py#L494-L496)
  - `original_query` immutable after client send; audit log records all three layers
- [x] 2.3 Define a "turn" as one user message + adjacent assistant message; load last `CONVERSATION_HISTORY_TURNS` turns by `created_at DESC`, cap per-message chars (~500 user / ~800 assistant, no full citation blob — review 3.2); exclude clarify-only assistant turns from history (D10, review P1-6)
- [x] 2.4 Pass only the standalone query into embed/retrieval (history MUST NOT enter embed/BM25); when not a follow-up and no typo, return the query near-verbatim
- [x] 2.5 Skip the contextualize LLM call only when history is empty AND the query does not match the noise heuristic (`rewrite_markers` token list from `_classify_query_fallback` at [langgraph_flow.py:424](server/app/core/langgraph_flow.py#L424) — evaluated directly, NOT by invoking the router). The skip check MUST share the same `rewrite_markers` list as the router fallback to prevent drift; extract to a shared constant or single helper. Apply `CONTEXTUALIZE_TIMEOUT_MS` and log `contextualize_latency_ms` in audit (review 3.1)
- [x] 2.6 Unit tests: follow-up condensed to standalone query; clean new-thread query skips contextualize; new-thread typo query still cleaned; history excluded from retrieval input; clarify turn excluded from history; skip-noise heuristic uses same `rewrite_markers` constant as router fallback (regression guard for drift)
- [x] 2.7 Integration test: ambiguous follow-up ("thế còn cái kia?") is contextualized before router and NOT routed to clarification; clean follow-up is NOT re-mangled by any rewrite step (review 4.3 + P1-3)
- [x] 2.8 Unit test: grade-retry rewrite writes ONLY `rewritten_query`; `original_query` and `contextualized_query` remain unchanged after retry; audit log contains all three query layers
- [x] 2.9 Define and wire history state contract (review 1.11 — P1): in `/chatbot/ask`, load history turns ONCE before persisting user message, build `state["history_turns"]` as a list of `{"role": str, "content": str}` (truncated per D1); pass into `init_chat_state`; contextualize node reads ONLY from `state["history_turns"]`, MUST NOT query the DB again
- [x] 2.10 Implement contextualize degrade path (review 1.7 — P1): on LLM timeout (`CONTEXTUALIZE_TIMEOUT_MS`) or error, set `contextualized_query = original_query`, set `answer_metadata["contextualize_degraded"] = true`, log at WARNING level, and continue flow — MUST NOT raise HTTP 503

## 3. History loading & current-message exclusion

- [x] 3.1 In `/chatbot/ask`, load thread history BEFORE persisting the current user message (or exclude the just-created `message.id`) so the current turn is not duplicated into the contextualize input ([chatbot.py:209-215](server/app/routers/chatbot.py#L209-L215), review 1.3 — P0)
- [x] 3.2 Refactor `_persist_message` ([chatbot.py:77-103](server/app/routers/chatbot.py#L77-L103)) to return `(thread_id, message_id)` so citations can be linked (review 2.2 — P0 blocker)
- [x] 3.3 Set explicit `thread.updated_at = func.now()` on message insert so sidebar sort reflects new activity (review 2.5)
- [x] 3.4 Set `threads.title` from the first user message (truncate ~50 chars) when creating a new thread
- [x] 3.5 Exclude clarify turns from history loaded for contextualize: drop assistant messages with clarify status (`clarification_generated`/`needs_clarification`, empty citations) so clarify prompts do not pollute the standalone query (D10, review P1-6)
- [x] 3.6 Refactor `_persist_message` commit boundary (review 1.8 — P0): change `_persist_message` from `db.commit()` to `db.flush()` only; caller (ask handler) holds the session open, inserts citations after assistant message flush, then issues a single `db.commit()` covering both assistant message + citations atomically. Stream path using `SessionLocal` maintains same atomicity within its block (flush → insert citations → commit). Unit test: simulate crash between flush and commit → verify no orphaned message row or citation row persists

## 4. Citation persistence

- [x] 4.1 In `/chatbot/ask`, persist each citation into `message_citations` tied to the assistant `message_id` in the SAME transaction (snapshot `source_title`/`snippet`/`page_number`/`document_id`/`document_version_id`/`block_id`/`chunk_id`/`citation_no`)
- [x] 4.1b Propagate `document_version_id` and `block_id` from retrieval to the citation dict built in `_answer` ([chatbot_flow.py:232-240](server/app/core/chatbot_flow.py#L232-L240)): currently missing `document_version_id`; `block_id` only exists nested in `retrieval.py:526`. If the ingestion pipeline does not yet produce `document_version_id`, set the field to `null` and document the limitation — do NOT block citation persistence on it
- [x] 4.2 Persistence rule keyed on retrieval success, not answer text (D7, review P1-4): `success` → persist content + citations; `partial_success` (retrieval OK, LLM failed) → persist message with null/empty content + the retrieved citations; `abstain`/`clarify` → persist placeholder/clarify text, NO citations
- [x] 4.3 Persist citations on the streaming path too — write assistant message + citation rows together after the stream completes; on mid-stream failure apply the `partial_success` rule ([chatbot.py:161-172](server/app/routers/chatbot.py#L161-L172)). Test: simulate SSE disconnect mid-stream → assert assistant message persisted with partial content + citations (not lost)
- [x] 4.4 Idempotency: re-persisting a `(thread_id, message_id)` replaces its citations (delete-then-insert in one transaction), never duplicates
- [x] 4.5 Unit test: citation rows written with correct snapshot fields and `citation_no` matching response; `partial_success` persists citations with empty content; `abstain`/`clarify` persists no citations

## 5. Orphan marking on document delete

- [x] 5.1 Add orphan hook at the soft-delete convergence point `_mark_document_deleted` ([items.py:227](server/app/routers/items.py#L227)) so ALL delete paths (explicit delete + reupload supersede at [items.py:168-172](server/app/routers/items.py#L168-L172)) trigger it: `UPDATE message_citations SET is_orphaned = true WHERE document_id = ?` (review 2.4)
- [x] 5.2 Ensure assistant message text is never modified — only citations marked
- [x] 5.3 Get-thread treats a citation as orphaned when `is_orphaned = true` OR source document is inactive (`deleted_at IS NOT NULL`, `status != 'ready'`, or `document_id` unresolvable) — current document state is the final source of truth so a missed hook cannot leak (review 1.4 — P0)
- [x] 5.4 Redact orphaned citations: keep `citation_no`, `is_orphaned: true`, `source_title`; null out `snippet`, `page_number`, `chunk_id`, `document_version_id`, `block_id` (review 1.7)
- [x] 5.5 Unit test: deleting a cited document marks citations orphaned + redacts snippet, message text intact; missed-hook case still detected on read

## 6. Permission re-check on thread open

- [x] 6.1 Re-check using the FULL contract: `ChatbotContractService.resolve_retrieval_contract(db, user)` + `assert_document_access(contract, doc_id)` ([chatbot_contract.py:80,128](server/app/core/chatbot_contract.py#L80)) — covers BOTH `DocumentMembership` AND `DocumentPermission`; do NOT reimplement a `DocumentPermission`-only SQL check (review 2.1 — P0)
- [x] 6.2 Resolve contract ONCE per thread read: collect the unique non-orphaned `document_id` set, resolve once, map mask decision per message (review 3.4)
- [x] 6.3 Masking rule: if user lost access to ANY non-orphaned source document of an answer, replace `content` with placeholder `"[Nội dung không khả dụng — bạn không còn quyền xem tài liệu nguồn của câu trả lời này.]"`, set `is_redacted: true`, `citations: []`; answers grounded only on orphaned docs are NOT masked (handled by §5)
- [x] 6.4 Unit tests: downgraded role masks answers from now-forbidden docs; access retained via membership-not-role NOT masked; answer on only-deleted docs not masked

## 7. Sidebar endpoints

- [x] 7.1 `GET /chatbot/threads` — list current user's threads (`id`, `title`, `updated_at`), newest first, with `?limit=&offset=`; empty result returns `200` with `[]`; enforce ownership
- [x] 7.2 `GET /chatbot/threads/{id}` — full thread: messages chronological + persisted citations, after applying orphan marking/redaction (§5) and permission masking (§6); cursor pagination `?before=message_id&limit=50`; 404 if not owner; 401 if unauthenticated
- [x] 7.3 Pydantic response schemas in `server/app/schemas/`: thread list item, thread detail, message (with `is_redacted`), citation (with `is_orphaned`); `contextualized_query` exposed in audit log only, NOT in public response (review 4.2)
- [x] 7.4 API tests: list/get success, empty list 200, ownership 404, auth 401, masked answer shape, orphaned citation shape

## 8. Verification

- [x] 8.1 Run `cd server && python -m pytest app/tests/ -q` — all new + existing chatbot tests pass
- [x] 8.2 `alembic upgrade head` applies cleanly; migration round-trips (upgrade + downgrade)
- [x] 8.3 Manual: new chat → follow-up → reopen thread → delete a cited doc → confirm orphaned marking + redaction + intact text; downgrade role → confirm masking
- [x] 8.4 Test: router MUST NOT route `QueryAction.REWRITE` after contextualize — graph has no `INTENT_ROUTER → REWRITE_QUERY` edge; assert `_route_after_router` can only return CLARIFY / RETRIEVAL / FALLBACK
- [x] 8.5 Test: transaction atomicity — assistant message + citations committed together; rollback mid-transaction leaves no orphan rows
- [x] 8.6 Test: contextualize timeout/error → `contextualized_query == original_query`, `contextualize_degraded == true` in audit, request succeeds (not 503)
