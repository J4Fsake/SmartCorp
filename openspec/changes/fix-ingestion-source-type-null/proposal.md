## Why

The ingestion pipeline is failing during citation persistence because `document_citations.source_type` is required in the database but the current ingestion flow is inserting citations without that field. This blocks document processing end-to-end and prevents newly uploaded documents from becoming searchable and citeable.

At the same time, the ingestion schema still carries a few legacy fields that do not have enough behavior behind them to justify keeping them in the relational model. Simplifying those fields now reduces schema drift and keeps the implementation aligned with the spec contract.

## What Changes

- Update ingestion persistence so every stored citation derives a valid `source_type` from the spec-level chunk/citation metadata, with legacy fields only as fallback compatibility.
- Make citation writes idempotent for retry and duplicate-job scenarios using a stable uniqueness strategy at the persistence boundary.
- Define the transactional boundary so citation persistence either completes as part of a consistent ingestion unit or the job is rolled back/marked failed with no partially exposed state.
- Remove legacy citation/evidence fields that are not backed by active logic: `source_text`, `chunk_index`, and `payload_json`.
- Add validation so schema-required attribution fields are always populated before persistence.
- Preserve existing ingestion behavior for chunking, embedding, and evidence generation while fixing the citation write path.

## Capabilities

### New Capabilities
- `ingestion-citation-persistence`: Ensure ingested documents can persist citations and related evidence without violating database constraints, while staying idempotent and consistent under retry or duplicate execution.

### Modified Capabilities
- `document-citations`: Citation records must include the schema-required source attribution fields during ingestion and persistence, while removing legacy fields that are no longer needed.
- `ingestion-jobs`: Ingestion jobs must handle duplicate execution, partial failure, and rollback/failed-state semantics consistently during citation persistence.

## Impact

- Backend ingestion service and Qdrant persistence layer.
- `document_citations` database writes and related ORM models/schemas.
- Celery ingestion tasks that currently fail mid-process on citation insert.
- Follow-up schema cleanup for citation/evidence models, transactional behavior, idempotency, and tests covering the reduced field set.
