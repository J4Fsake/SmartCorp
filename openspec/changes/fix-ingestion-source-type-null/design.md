## Context

The ingestion pipeline currently persists document citations into the `document_citations` table without providing a value for `source_type`, but the database schema requires that field to be non-null. This causes ingestion jobs to fail after chunking and embedding succeed, which means uploaded documents never finish processing and cannot be reliably searched or cited.

This change is narrow but cross-cutting: it affects the ingestion service, the Qdrant persistence layer, ORM models/schemas, and the ingestion task flow. The goal is to restore a stable end-to-end ingestion path without changing the broader ingestion architecture. As part of that cleanup, we also want to remove legacy relational fields that do not have active behavior behind them.

## Goals / Non-Goals

**Goals:**
- Ensure every citation persisted during ingestion derives a valid `source_type` from the spec-level chunk/citation metadata.
- Prevent database integrity errors when writing `document_citations`.
- Make citation persistence idempotent under retry, duplicate delivery, or concurrent job execution.
- Define a clear transactional boundary so citation failure does not leave misleading partial state exposed.
- Remove legacy fields that are not backed by active logic: `source_text`, `chunk_index`, and `payload_json`.
- Preserve source traceability for downstream citation and Q&A features.

**Non-Goals:**
- Redesign the citation schema beyond removing clearly unused legacy fields.
- Change the chunking, embedding, or retrieval logic beyond what is needed to satisfy citation persistence and schema cleanup.
- Introduce new external dependencies or a new persistence subsystem.
- Rework historical data for legacy rows in this change.

## Decisions

1. **Resolve `source_type` in a strict priority order: `chunk.type` → `chunk.source_type` → hard default `text`.**
   - Rationale: the spec-level content type should be the source of truth, while allowing parser-provided source hints to survive as a secondary signal and preserving a deterministic fallback for ordinary text documents.
   - Alternatives considered:
     - Prefer `chunk.source_type` first: rejected because it weakens the spec contract and makes source semantics depend on parser behavior.
     - Use path-specific `source_type` mapping: rejected because it fragments the contract across upload/retry/resume/backfill code paths.

2. **Make citation writes idempotent using `document_id + chunk_id` as the stable uniqueness key.**
   - Rationale: retries and duplicate worker delivery are normal in Celery-style systems, and the document/chunk pair is the smallest deterministic identity that matches the ingestion contract.
   - Alternatives considered:
     - Include content hash or full provenance payload in the key: rejected because it makes idempotency harder to reason about and can allow duplicate semantic citations for the same chunk.
     - Insert-only without conflict handling: rejected because duplicate jobs can create duplicate citations or hard failures.

3. **Treat citation persistence failure as a job-level failure, while allowing partial state to remain for retry/overwrite cleanup.**
   - Rationale: if Qdrant writes succeed but DB citation insert fails, the job should be marked failed with `last_error` so orchestration and support tooling can retry or overwrite consistently.
   - Alternatives considered:
     - Allow partial state and silently mark success: rejected because it hides traceability breakage.
     - Roll back Qdrant and DB in one distributed transaction: rejected because it adds complexity without a strong v1 requirement and is brittle across services.

4. **Remove legacy fields only after confirming they are not part of an active contract.**
   - Rationale: fields without behavior add maintenance cost, but removing them prematurely could break hidden callers.
   - Alternatives considered:
     - Keep all fields for compatibility: rejected because it preserves schema noise and duplication.
     - Defer cleanup indefinitely: rejected because it keeps the model more complex than the current spec requires.

5. **Keep the default `source_type` behavior explicit and test-covered.**
   - Rationale: the ingestion flow should not rely on implicit ORM behavior. A named default or validation rule makes the contract clear and easier to maintain.
   - Alternatives considered:
     - Infer `source_type` from chunk metadata at every call site: rejected because the value is already known at persistence time and repeated inference increases complexity.

## Risks / Trade-offs

- [Risk] The chosen `source_type` may not match all provenance nuances → Mitigation: use the spec-level chunk metadata as the primary source and legacy fields only as fallback compatibility.
- [Risk] Idempotency rules may hide unintended duplicates if the stable key is too broad → Mitigation: define the unique key around document/chunk identity and test retry/concurrency paths.
- [Risk] Rollback/compensation logic may be expensive or complex → Mitigation: keep the transactional boundary as small as possible and explicitly mark failures instead of exposing partial success.
- [Risk] Removing legacy fields could affect unreviewed consumers → Mitigation: verify the fields are not used in API responses, downstream jobs, or tests before dropping them.
- [Risk] Additional validation may reject some previously tolerated records → Mitigation: limit validation to required fields and keep behavior aligned with the current schema.
- [Risk] Hidden callers may still bypass the fixed persistence path → Mitigation: add tests around the shared persistence code path rather than only task-level tests.
