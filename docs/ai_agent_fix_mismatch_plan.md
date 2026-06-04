# AI Agent Execution Plan: Fix Citation/Ingress Contract Mismatches

## Goal
Bring the ingestion, citation, and evidence pipeline into strict alignment with the current codebase schema contract.

## Source of truth
The codebase schema is the source of truth. Do **not** modify the database schema to fit the current bug unless a deliberate migration is required for a broader contract change.

## Scope of work
Focus on the following mismatch areas:

1. `document_citations` persistence must always include all required fields defined by the codebase contract.
2. `document_evidence` persistence must always include all required fields defined by the codebase contract.
3. Ingestion chunk normalization must always produce valid citation/evidence payloads.
4. Remove dead or redundant code paths that compute values but never use them.
5. Add regression tests for missing-field and duplicate-delivery cases.

## Current contract summary

### `DocumentCitation`
Required fields currently expected by the codebase:
- `document_id`
- `chunk_id`
- `source_type`
- `snippet`

Nullable or auto-generated:
- `page_number`
- `created_at`

Unique constraint:
- `document_id + chunk_id`

### `DocumentEvidence`
Required fields currently expected by the codebase:
- `document_id`
- `chunk_id`
- `source_hash`

Nullable or auto-generated:
- `page_number`
- `created_at`

## Field-level cleanup guidance

### `Citation.confidence`
Current status: appears to be metadata only, with no downstream business logic consumer.

Recommended action:
- Keep it only if you expect imminent use for scoring/audit/debugging.
- Otherwise remove it from the model and from all construction sites.
- If retained, document clearly that it is non-persistent metadata.

### Other likely redundant fields in citation/evidence payloads
Review these fields for actual consumers before removing them:
- `char_start_index`
- `char_end_index`
- `bbox`
- `file_url`
- `parent_id`
- `chunk_order`
- `evidence_kind`
- `artifact_ref`

Do **not** remove fields until you confirm they are unused by API responses, tests, or future retrieval logic.

## Execution steps

### Step 1: Verify schema contract in code
Inspect these files and confirm current required fields:
- `server/app/model/document_citation.py`
- `server/app/model/document_evidence.py`
- `server/app/schemas/qdrant_schema.py`
- `server/app/services/qdrant_service.py`
- `server/app/services/ingestion_service.py`

### Step 2: Harden normalization
Ensure citation/evidence generation always has the required values:
- `snippet` must fallback from `chunk.snippet` to `chunk.text[:500]` or equivalent safe text source.
- `source_type` must resolve using the priority order already defined in the codebase.
- `chunk_id` must be required before persistence.
- `source_hash` must be present for evidence rows.

### Step 3: Harden persistence boundary
In the relational persistence path:
- validate required citation fields before insert
- validate required evidence fields before insert
- fail fast with explicit error messages
- keep idempotent upsert/dedup behavior on `document_id + chunk_id`

### Step 4: Remove dead code / redundant paths
Review for code that is computed but not used.
A known candidate is the unused `citation_bundle` variable in ingestion.

Remove redundant code only after confirming no tests or downstream callers depend on it.

### Step 5: Add regression tests
Add tests that prove:
- citation rows fail early when required fields are missing
- a missing `snippet` is derived from text fallback when possible
- duplicate citation delivery does not create duplicate rows
- concurrent or retried persistence does not raise integrity errors

### Step 6: Run validation
After changes, run:
- lint on edited Python files
- ingestion-related tests
- any targeted tests that cover citation persistence

## Acceptance criteria
The fix is complete when all of the following are true:
- No ingestion run fails because required citation fields are omitted by normalization or persistence.
- `document_citations` inserts always include `snippet` and other required fields.
- `document_evidence` inserts always include `source_hash` and other required fields.
- Duplicate or retried citation persistence remains idempotent.
- Any removed field has been confirmed unused by code and tests.
- Lint and tests pass for the touched files.

## Caution
Do not remove fields like `confidence` blindly.
First verify whether any of the following consume them:
- API response schemas
- search/ranking logic
- tests
- future retrieval or audit workflows

If no consumer exists, then removing the field is safe and can be done in a focused cleanup commit.
