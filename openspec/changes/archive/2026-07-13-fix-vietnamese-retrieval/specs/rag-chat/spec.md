## MODIFIED Requirements

### Requirement: Query rewriting for follow-up questions
The RAG orchestration service SHALL rewrite follow-up questions into standalone retrieval queries in a single contextualize step that runs BEFORE the intent router, using the most recent N turns of conversation history (`CONVERSATION_HISTORY_TURNS`, default 5) as context. This contextualize step ALSO performs typo/noise cleaning, replacing the former `router → REWRITE_QUERY` pre-retrieval branch, which MUST be removed. History MUST inform the contextualize step only and MUST NOT be concatenated into the embedded or BM25-searched query text. The grade-retry rewrite branch (`GRADE → REWRITE_QUERY`) remains and MUST operate on the contextualized query as input, writing its output to `rewritten_query`; subsequent retrieval passes after grade-retry MUST search using `rewritten_query` when present, while `contextualized_query` and `original_query` MUST remain immutable for audit. The contextualize step MUST preserve the user's primary language (`vi`, `en`, or `mixed`) in its output and MUST NOT translate the query to another language unless resolving an explicit mixed-language ambiguity in the conversation.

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

#### Scenario: Vietnamese follow-up preserves language
- **WHEN** a Vietnamese follow-up such as `còn cái kia thì sao?` is contextualized with sufficient thread history
- **THEN** the contextualized standalone query MUST remain in Vietnamese (not translated to English)

#### Scenario: English follow-up preserves language
- **WHEN** an English follow-up such as `what about that one?` is contextualized with sufficient thread history
- **THEN** the contextualized standalone query MUST remain in English (not translated to Vietnamese)

#### Scenario: Grade-retry uses rewritten query for search
- **WHEN** the grade node routes to `REWRITE_QUERY` and produces a non-empty `rewritten_query`
- **THEN** the next retrieval pass MUST embed and search using `rewritten_query`
- **AND** MUST NOT repeat search with the unchanged `contextualized_query` alone

#### Scenario: Grade-retry rewrite preserves language
- **WHEN** `language` is `vi` and the grade node routes to rewrite
- **THEN** the `rewritten_query` produced MUST remain primarily Vietnamese
- **AND** the rewrite prompt MUST explicitly instruct the LLM to preserve the input language without translation

#### Scenario: Grade-retry rewrite preserves English
- **WHEN** `language` is `en` and the grade node routes to rewrite
- **THEN** the `rewritten_query` produced MUST remain primarily English
- **AND** the rewrite prompt MUST explicitly instruct the LLM to preserve the input language without translation

#### Scenario: Empty rewrite falls back to language-aware suffix
- **WHEN** the rewrite LLM returns an empty string or whitespace-only output
- **THEN** `rewritten_query` MUST be set to `contextualized_query` + a language-aware suffix (`chính sách hiện hành` for `vi`, `relevant policy current version` for `en`)

#### Scenario: Grade-retry preserves audit immutability
- **WHEN** a grade-retry rewrite cycle produces `rewritten_query`
- **THEN** `original_query` and `contextualized_query` MUST NOT be overwritten in state
- **AND** retrieval MUST NOT write the resolved search string back to `current_query` (use `retrieval_query_used` in `answer_metadata` for audit if needed)

#### Scenario: Language resolution uses retrieval query on retry N>1
- **WHEN** a grade-retry rewrite has occurred and retrieval is invoked again (retry N > 1)
- **THEN** the grade language heuristic MUST evaluate the query string that retrieval actually used (i.e., `rewritten_query` / `active_query`) — not the static `contextualized_query` — to determine whether VI threshold applies

## ADDED Requirements

### Requirement: Multilingual query noise and ambiguity heuristics
The RAG orchestration fallback router and contextualize skip heuristic SHALL recognize Vietnamese typo and ambiguity markers in addition to existing English markers. Two separate marker lists serve two distinct purposes and MUST NOT be merged into a single constant:

- **`VI_NOISE_MARKERS`** — used by the contextualize skip heuristic to determine whether a new-thread query needs LLM cleaning (same purpose as existing `REWRITE_MARKERS` for English). Extending `REWRITE_MARKERS` with VI entries satisfies this, but the constant MUST be documented as the *contextualize-skip* signal only.
- **`VI_AMBIGUOUS_MARKERS`** — used by the fallback router heuristic to route queries to `clarify` when insufficient standalone meaning is present. This list MUST NOT be conflated with noise detection.

Normative values (normalized lowercase, no diacritics, for consistent matching):

`VI_NOISE_MARKERS` (additions to existing `REWRITE_MARKERS`): `chinh sach`, `nghi phep`, `bao hiem`, `hop dong`, `quy dinh`, `nhan vien`, `luong`, `phep`

`VI_AMBIGUOUS_MARKERS`: `cai nay`, `cai kia`, `the con`, `con cai`, `cai do`

#### Scenario: Vietnamese typo triggers contextualize on new thread
- **WHEN** a new-thread query contains a token matching any entry in `VI_NOISE_MARKERS` (after lowercase + diacritic-fold normalization)
- **THEN** the contextualize step MUST NOT be skipped solely because thread history is empty

#### Scenario: Vietnamese ambiguous fragment routes to clarify
- **WHEN** a query contains any token from `VI_AMBIGUOUS_MARKERS` AND thread history is empty
- **THEN** the fallback router heuristic MUST return `clarify` (not `retrieve`)

#### Scenario: English typo still triggers contextualize on new thread
- **WHEN** a new-thread query contains a token matching existing `REWRITE_MARKERS` (e.g., `polciy`)
- **THEN** the contextualize step MUST NOT be skipped solely because thread history is empty
- **AND** existing English noise detection MUST NOT be removed or weakened by VI marker additions

### Requirement: Bilingual orchestration contract
The RAG orchestration service SHALL treat Vietnamese and English as first-class supported languages. Vietnamese-specific fixes (VI markers, `CONFIDENCE_THRESHOLD_VI`, diacritic heuristics) MUST NOT remove, weaken, or replace existing English behavior (`REWRITE_MARKERS`, `CONFIDENCE_THRESHOLD`, English contextualize/rewrite preservation).

#### Scenario: English query uses default threshold unchanged
- **WHEN** router sets `state["language"] = "en"` and top chunk raw rerank score is 0.56
- **THEN** grade MUST use `CONFIDENCE_THRESHOLD` (0.55) and MUST route to answer
- **AND** MUST NOT apply `CONFIDENCE_THRESHOLD_VI`

#### Scenario: English answer for English question
- **WHEN** resolved language is `en` and retrieval succeeds
- **THEN** the answer prompt MUST instruct the model to respond in English

### Requirement: Grade language resolution
Before selecting a confidence threshold, the grade node SHALL resolve the effective language using the following priority order:

1. `state["language"]` set by router LLM — if value is `vi`, `en`, or `mixed`, use it directly.
2. Vietnamese heuristic — if router returned `unknown`, inspect the **query text that retrieval used for the current pass** (i.e., `rewritten_query` / `active_query` for retry N>1, or `contextualized_query` for first pass) for: presence of Unicode Vietnamese diacritics OR match against `VI_NOISE_MARKERS` (without conflating the two lists' purposes).
3. Default — if neither resolves, use `unknown` and apply `CONFIDENCE_THRESHOLD`.

The resolved language MUST be logged as `language_resolution_method` (`router` | `heuristic` | `default`) in `answer_metadata` so that false-negative VI detection rate can be measured post-deploy.

#### Scenario: Router language vi used directly
- **WHEN** router sets `state["language"] = "vi"` and top chunk raw rerank score is 0.52
- **THEN** grade MUST use `CONFIDENCE_THRESHOLD_VI` (default 0.50) and MUST route to answer

#### Scenario: Router unknown falls back to heuristic on VI query
- **WHEN** router sets `language: unknown` and the retrieval query string contains Vietnamese diacritics or a `VI_NOISE_MARKERS` match
- **THEN** grade MUST apply `CONFIDENCE_THRESHOLD_VI` and MUST log `language_resolution_method: heuristic`

#### Scenario: Unknown with no VI signal uses default threshold
- **WHEN** router sets `language: unknown` and query has no VI diacritics and no `VI_NOISE_MARKERS` match
- **THEN** grade MUST use `CONFIDENCE_THRESHOLD` (0.55) and log `language_resolution_method: default`

#### Scenario: Language heuristic evaluates rewritten query on retry
- **WHEN** grade-retry produced `rewritten_query = "chinh sach hien hanh"` and retrieval used it for the second pass
- **THEN** grade's language heuristic MUST match against `"chinh sach hien hanh"` (the active retrieval query), not the original `contextualized_query`

### Requirement: Language-aware grade confidence gating
The RAG grade node SHALL select confidence thresholds and score sources based on resolved `language` and reranker outcome. Grade MUST evaluate the **top-1 chunk only** after rerank sort.

| Condition | Score used | Threshold |
|-----------|-----------|-----------|
| `is_fallback=false` AND `rerank_score` present | raw `rerank_score` | `CONFIDENCE_THRESHOLD_VI` (0.50) if `language=vi`; else `CONFIDENCE_THRESHOLD` (0.55) |
| `is_fallback=false` AND `rerank_score` absent | `normalized_score` | same language-based selection above |
| `is_fallback=true` | `normalized_score` | `CONFIDENCE_THRESHOLD_FALLBACK` (default **0.60**, lowered from 0.70) |

`CONFIDENCE_THRESHOLD_FALLBACK` default SHALL be `0.60` (lowered from `0.70` per ADR-0012; does not modify ADR-0004 which defines the response contract).

#### Scenario: Vietnamese query uses VI threshold with raw rerank score
- **WHEN** resolved language is `vi`, `is_fallback=false`, and top chunk has `rerank_score=0.52`
- **THEN** grade MUST compare `0.52` against `CONFIDENCE_THRESHOLD_VI` (0.50) and MUST route to answer

#### Scenario: Raw rerank score used when reranker succeeds
- **WHEN** resolved language is `en`, reranking completes without fallback, top chunk has `rerank_score=0.48`
- **THEN** grade MUST use `rerank_score=0.48` (not `normalized_score`) for comparison against `CONFIDENCE_THRESHOLD` (0.55) and MUST route to rewrite/fallback

#### Scenario: Fallback uses normalized score and lower threshold
- **WHEN** reranker failed and `is_fallback=true` for top chunk
- **THEN** grade MUST use `normalized_score` against `CONFIDENCE_THRESHOLD_FALLBACK` (0.60)

#### Scenario: Top chunk lacks rerank_score — treated as fallback path
- **WHEN** `is_fallback=false` but top chunk does not have a `rerank_score` key (trailing candidate outside RERANK_K)
- **THEN** grade MUST treat the chunk as if `is_fallback=true` and use `normalized_score` + `CONFIDENCE_THRESHOLD_FALLBACK`

#### Scenario: Language-aware rewrite fallback suffix
- **WHEN** grade-retry rewrite LLM fails and resolved language is `vi`
- **THEN** the fallback `rewritten_query` MUST append a Vietnamese retrieval hint suffix, not an English-only suffix

#### Scenario: English rewrite fallback suffix
- **WHEN** grade-retry rewrite LLM fails and resolved language is `en`
- **THEN** the fallback `rewritten_query` MUST append `relevant policy current version`, not a Vietnamese-only suffix

#### Scenario: Mixed language uses default threshold
- **WHEN** resolved language is `mixed`
- **THEN** grade MUST use `CONFIDENCE_THRESHOLD` (0.55), not `CONFIDENCE_THRESHOLD_VI`

### Requirement: Language propagated to answer generation
The RAG answer node SHALL instruct the LLM to respond in the same language as the user's question when resolved `language` is known.

#### Scenario: Vietnamese answer for Vietnamese question
- **WHEN** resolved language is `vi` and retrieval succeeds
- **THEN** the answer prompt MUST instruct the model to respond in Vietnamese

#### Scenario: Mixed language answer
- **WHEN** resolved language is `mixed`
- **THEN** the answer prompt MUST instruct the model to match the user's mix, prioritizing Vietnamese if the query is primarily Vietnamese

### Requirement: Stream error classification
The backend streaming path SHALL classify LLM and infrastructure failures into distinct `error.code` values emitted in the SSE `error` event, so the UI can surface targeted notices without parsing raw exception messages.

| `error.code` | Trigger condition |
|---|---|
| `LLM_QUOTA_EXHAUSTED` | Gemini API rate-limit or quota error during stream |
| `LLM_STREAM_TIMEOUT` | Stream exceeds `STREAM_TIMEOUT_SECONDS` without completion |
| `LLM_GENERATION_FAILED` | All other generation failures |

SSE event sequence contract: `metadata` → `token*` → optional `error` → `done`. After an `error` event, the server MUST still emit `done`. `done.status` is the source of truth for `partial_success`; the `error` event signals classification only.

#### Scenario: Quota exhausted during stream
- **WHEN** Gemini stream raises a quota or rate-limit exception
- **THEN** the server MUST emit an `error` event with `error.code = LLM_QUOTA_EXHAUSTED` before the `done` event

#### Scenario: Stream timeout
- **WHEN** stream duration exceeds `STREAM_TIMEOUT_SECONDS`
- **THEN** the server MUST emit an `error` event with `error.code = LLM_STREAM_TIMEOUT` before the `done` event

#### Scenario: Generic generation failure
- **WHEN** any other exception occurs during stream generation
- **THEN** the server MUST emit an `error` event with `error.code = LLM_GENERATION_FAILED`

#### Scenario: done event always follows error
- **WHEN** an `error` event is emitted during stream
- **THEN** the server MUST still emit a `done` event with `status: partial_success` after the error

## Known Limitations (rag-chat)

- **VI_NOISE_MARKERS coverage gap:** The normative list contains 8 entries. Real traffic will contain many Vietnamese no-diacritic queries not covered by this list; those will fall through to the `unknown` language path and rely on the Unicode diacritic heuristic in the grade language resolution requirement above. The heuristic handles the majority of typed Vietnamese text (users who type with diacritics enabled). Queries from users who always type without diacritics will still be misclassified as `unknown` if they don't match the marker list. Mitigation: log `language_resolution_method` post-deploy and expand `VI_NOISE_MARKERS` in a follow-up based on observed traffic. This is an accepted residual gap in the v1 design per ADR-0012.
- **Grade-retry language re-evaluation cost:** Language heuristic re-evaluates on each retry pass using the active query. This is intentional for accuracy but means a query that starts as EN-classified and rewrites to VI-looking text could change thresholds mid-session. Operators should monitor `language_resolution_method` distribution across retry N=1/2/3 in audit logs.
- **Cross-language Q&A:** Users may ask in one language about documents in another; dense embeddings provide best-effort cross-lingual recall but orchestration does not translate queries or filter corpus by language. Answer generation follows the user's query language, not the retrieved chunk language.
- **`rewrite_query_node` stub in langgraph_flow.py:** The grade-retry rewrite behavior is defined by the canonical implementation path. Any legacy stub node MUST NOT diverge in behavior. Reconciliation of the two paths is recorded in `design.md` D4 and is an implementation concern, not a spec behavioral contract.
