## 1. Database Migration

- [x] 1.1 Add or align the `documents`, `document_permissions`, `ingestion_jobs`, `document_citations`, and `document_evidence` tables with the finalized v1 schema, enums, defaults, and constraints.
- [x] 1.2 Add the required foreign keys, unique constraints, not-null constraints, and status defaults for document and job records.
- [x] 1.3 Ensure chunk traceability fields required by Qdrant payloads are represented in relational storage.

## 2. Model / Entity Layer

- [x] 2.1 Update document, permission, ingestion job, citation, and evidence models to match the finalized schema and enum values.
- [x] 2.2 Expose document status, latest job summary, and permission lists through model serialization for API responses.
- [x] 2.3 Keep the model layer aligned with `document_permissions` as the source of truth for allowed roles.

## 3. Business Logic

- [x] 3.1 Implement upload validation for supported file types, max size, empty file rejection, and permission payload validation.
- [x] 3.2 Implement document creation, permission persistence, and job creation as one atomic upload flow.
- [x] 3.3 Implement the ingestion pipeline state machine with `queued`, `running`, `succeeded`, `failed`, and `retrying` job states plus `pending`, `processing`, `ready`, and `failed` document states.
- [x] 3.4 Persist chunk metadata for `document_id`, `chunk_id`, `chunk_index`, `page_number`, `allowed_roles`, `effective_date`, `source_filename`, and `content_hash` before Qdrant indexing.
- [x] 3.5 Implement failure cleanup for partial vector writes and transient artifacts.
- [x] 3.6 Implement retry behavior that creates a new job attempt for failed jobs only.

## 4. API Endpoints

- [x] 4.1 Implement `POST /api/documents` with the final multipart request contract and stable `error` response shape.
- [x] 4.2 Implement `GET /api/documents/{document_id}` to return document state plus latest job summary.
- [x] 4.3 Implement `GET /api/ingestion-jobs/{job_id}` to return operational progress.
- [x] 4.4 Implement `POST /api/ingestion-jobs/{job_id}/retry` to retry failed jobs and return the new job id.

## 5. Retrieval / Indexing

- [x] 5.1 Update Qdrant payload construction to mirror allowed roles and chunk traceability metadata.
- [x] 5.2 Enforce authorization during retrieval with both Qdrant filtering and application-level permission checks.
- [x] 5.3 Update permission-change handling so documents are re-synced or reindexed when role permissions change.
