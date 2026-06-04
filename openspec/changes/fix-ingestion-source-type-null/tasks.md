## 1. Citation persistence fix

- [x] 1.1 Update the shared citation persistence path to derive `source_type` from the spec-level chunk/citation metadata, with legacy fields only as fallback compatibility
- [x] 1.2 Add or adjust validation so required citation fields are checked before database insert
- [x] 1.3 Ensure the fix is applied in the Qdrant persistence flow used by ingestion jobs
- [x] 1.4 Add idempotent insert/upsert behavior for duplicate or retried citation persistence attempts
- [x] 1.5 Define the rollback or compensation behavior so citation failure cannot be exposed as a completed ingestion

## 2. Schema simplification

- [x] 2.1 Remove `source_text` from the relational citation/evidence model if it is not required by any active ingestion or retrieval logic
- [x] 2.2 Remove `chunk_index` from the relational citation/evidence model if ordering can be derived from existing identifiers or payload metadata
- [x] 2.3 Remove `payload_json` from `document_evidence` if the field is only duplicating normalized payload data and has no active consumer
- [x] 2.4 Update ORM models, schemas, and migrations to match the simplified database contract

## 3. Model and schema alignment

- [x] 3.1 Review ORM models and schemas for `document_citations` and `document_evidence` to confirm required fields match the database contract
- [x] 3.2 Update any defaults or field mappings needed so citations can be constructed without null required fields
- [x] 3.3 Confirm backward-compatible handling for legacy rows that still exist without backfilling them in this change

## 4. Verification

- [x] 4.1 Add or update tests covering successful citation persistence during ingestion
- [x] 4.2 Add a regression test for the `source_type` not-null failure case
- [x] 4.3 Add tests for retry, duplicate delivery, or concurrent worker execution to prove citation writes stay idempotent
- [x] 4.4 Add tests that assert removed fields are not required by the ingestion flow or consumer surface touched by this change
- [x] 4.5 Run the ingestion-related test suite and confirm the pipeline completes without integrity errors
