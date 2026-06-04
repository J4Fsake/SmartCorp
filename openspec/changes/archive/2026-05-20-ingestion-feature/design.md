## Context

This change defines the v1 ingestion contract for uploading documents, processing them asynchronously, and making them retrievable only to authorized roles. The relational database is the source of truth for documents, permissions, ingestion jobs, citations, and evidence. Qdrant stores derived chunk payloads for retrieval and filtering.

## Goals

- Define one upload API, one document status API, one job status API, and one retry API.
- Persist enough data to track processing state, errors, permissions, citations, and evidence.
- Enforce authorization consistently at upload, indexing, and retrieval.
- Keep the v1 pipeline simple, deterministic, and idempotent.

## Non-Goals

- Per-user ACLs or custom share links.
- Manual pipeline orchestration beyond retrying a failed job.
- Historical stage analytics or observability beyond current stage, timestamps, and error details.
- Re-architecting retrieval or chat flows outside ingestion-related filtering.

## Decisions

### 1. Relational tables are authoritative
`documents`, `document_permissions`, `ingestion_jobs`, `document_citations`, and `document_evidence` are the authoritative records. Qdrant payloads are derived data and can be rebuilt from relational state.

**Rationale:** permission and traceability decisions must remain queryable without depending on vector storage.

### 2. Expose four API surfaces
The v1 surface is:
- `POST /api/documents` for upload and ingestion creation
- `GET /api/documents/{document_id}` for document state
- `GET /api/ingestion-jobs/{job_id}` for job state
- `POST /api/ingestion-jobs/{job_id}/retry` for retrying a failed ingestion job

**Rationale:** clients need a document-centric view for content status and a job-centric view for operational progress. Retry must be explicit rather than implicit.

### 3. Use coarse, explicit state machines
Document status values are `pending`, `processing`, `ready`, and `failed`. Job status values are `queued`, `running`, `succeeded`, `failed`, and `retrying`. Job stage values are `validate`, `persist`, `extract`, `chunk`, `embed`, `index`, `finalize`, and `cleanup`.

**Rationale:** coarse states are enough for UX and retry behavior while keeping implementation predictable.

### 4. Mirror allowed roles into Qdrant payloads
`document_permissions` stores the allowed roles for each document. At index time, each chunk payload must include the document's allowed roles so Qdrant filtering can reject unauthorized retrieval quickly.

**Rationale:** the database remains authoritative, while Qdrant supports fast access filtering.

### 5. Preserve chunk traceability in payloads and citation records
Every indexed chunk must carry `document_id`, `chunk_id`, `chunk_index`, `page_number` when available, `allowed_roles`, `effective_date`, `source_filename`, and `content_hash` in payload metadata. `document_citations` and `document_evidence` store the relational traceability record.

**Rationale:** citations must be reproducible even after file reprocessing or permission changes.

### 6. Retry only failed jobs
Retry is allowed only when the latest job status is `failed`. A retry creates a new ingestion run tied to the same document, resets the document to `pending`, and re-executes the full pipeline.

**Rationale:** retries should be deterministic and auditable instead of partially resuming unknown state.

### 7. Permission changes are synchronized by reindexing
If document allowed roles change after indexing, the database permission rows are updated first, then the document is reindexed so Qdrant payloads match the new role set.

**Rationale:** retrieval must not depend on stale vector payloads.

## API Contract

### POST /api/documents
- Auth: required.
- Purpose: validate and accept an upload, create the document record, create permissions, create the ingestion job, and enqueue asynchronous processing.
- Request: `multipart/form-data` with fields:
  - `file` required file
  - `allowed_roles` required JSON array of role identifiers; at least one role required
  - `effective_date` optional ISO-8601 date-time string; defaults to upload time
- Successful response `201`:
  - `document_id`
  - `job_id`
  - `document_status`
  - `job_status`
  - `filename`
  - `mime_type`
  - `file_size`
  - `allowed_roles`
  - `effective_date`
  - `created_at`
- Error response `4xx/5xx`:
  - `error`: `{ code, message, details }`
- Common error codes:
  - `UNAUTHORIZED`
  - `FORBIDDEN`
  - `UNSUPPORTED_FILE_TYPE`
  - `FILE_TOO_LARGE`
  - `EMPTY_FILE`
  - `VALIDATION_FAILED`
  - `CONFLICT`
  - `INTERNAL_ERROR`
- `details` is nullable and may include structured fields such as `field`, `reason`, `max_size_bytes`, `received_size_bytes`, `supported_types`, or `job_id`.

### GET /api/documents/{document_id}
- Auth: required.
- Purpose: return document status and the latest ingestion job summary.
- Response `200` includes:
  - `document_id`, `status`, `filename`, `mime_type`, `file_size`, `owner_id`, `uploaded_by`, `effective_date`, `allowed_roles`, `created_at`, `updated_at`, `ready_at`, `failed_at`, `failure_code`, `failure_message`
  - `latest_job`: `{ job_id, status, current_stage, error_code, error_message, started_at, finished_at, attempt_number, created_at, updated_at }`
- Access rule: the caller must have at least one role in `allowed_roles`, otherwise return `FORBIDDEN`.

### GET /api/ingestion-jobs/{job_id}
- Auth: required.
- Purpose: return operational progress for a specific job.
- Response `200` includes:
  - `job_id`, `document_id`, `status`, `current_stage`, `attempt_number`, `error_code`, `error_message`, `started_at`, `finished_at`, `created_at`, `updated_at`
- Access rule: same role check as document visibility.

### POST /api/ingestion-jobs/{job_id}/retry
- Auth: required.
- Purpose: create a new ingestion attempt for a failed job.
- Precondition: the latest job for that document must be `failed`.
- Response `201` returns:
  - `document_id`
  - `job_id` for the new attempt
  - `document_status`
  - `job_status`
- If the precondition is not met, return `409 CONFLICT`.

## Schema and State Machine

### Document
Required columns:
- `id` UUID primary key
- `filename` string not null
- `mime_type` string not null
- `file_size` integer not null
- `storage_path` string not null
- `owner_id` UUID not null
- `uploaded_by` UUID not null
- `status` enum `pending` | `processing` | `ready` | `failed`, default `pending`, not null
- `effective_date` datetime not null, default current time
- `created_at` datetime not null
- `updated_at` datetime not null
- `ready_at` datetime nullable
- `failed_at` datetime nullable
- `failure_code` string nullable
- `failure_message` string nullable
- `deleted_at` datetime nullable only if soft-delete already exists elsewhere

### Document permission
Required columns:
- `id` UUID primary key
- `document_id` UUID not null foreign key
- `role` string not null
- `created_at` datetime not null

Constraints:
- unique `(document_id, role)`
- at least one permission row per document

### Ingestion job
Required columns:
- `id` UUID primary key
- `document_id` UUID not null foreign key
- `status` enum `queued` | `running` | `succeeded` | `failed` | `retrying`, default `queued`, not null
- `current_stage` enum `validate` | `persist` | `extract` | `chunk` | `embed` | `index` | `finalize` | `cleanup`, nullable before execution
- `attempt_number` integer not null default 1
- `error_code` string nullable
- `error_message` string nullable
- `started_at` datetime nullable
- `finished_at` datetime nullable
- `created_at` datetime not null
- `updated_at` datetime not null

### Citation and evidence
Required citation fields:
- `id` UUID primary key
- `document_id` UUID not null
- `chunk_id` string not null
- `chunk_index` integer not null
- `page_number` integer nullable
- `source_text` text nullable if stored elsewhere
- `created_at` datetime not null

Required evidence fields:
- `id` UUID primary key
- `document_id` UUID not null
- `chunk_id` string not null
- `page_number` integer nullable
- `source_hash` string not null
- `payload_json` JSON not null
- `created_at` datetime not null

### Lifecycle rules
- Document starts as `pending` when upload is accepted.
- Document becomes `processing` when the job starts running.
- Document becomes `ready` only after successful indexing and finalization.
- Document becomes `failed` if any pipeline step fails after cleanup completes.
- Job starts as `queued`, changes to `running` at task start, `succeeded` at finalization success, and `failed` on any unrecoverable error.
- `current_stage` must be updated before each pipeline step executes.
- Only the latest job for a document determines the current document status.

## Validation Rules

- Supported file types: PDF (`application/pdf`), DOCX (`application/vnd.openxmlformats-officedocument.wordprocessingml.document`), and Markdown (`text/markdown` and `.md` uploads resolved by extension).
- Max file size: 25 MB.
- Empty files are rejected with `EMPTY_FILE`.
- Unsupported files are rejected before any document or job row is committed.
- Scanned PDFs are allowed only if text extraction returns usable text; otherwise fail with `EXTRACTION_FAILED` and `details.reason = "no_extracted_text"`.
- Extraction failures after upload create a failed job and failed document state.

## Pipeline

### Order of execution
1. Validate file metadata and permission payload.
2. Persist the document and permission rows.
3. Create the ingestion job.
4. Extract text.
5. Chunk the extracted text.
6. Create embeddings.
7. Index chunk payloads in Qdrant.
8. Persist citation and evidence records.
9. Mark the job `succeeded` and document `ready`.

### Idempotency
- `POST /api/documents` must reject duplicate submissions that reuse the same storage checksum and uploader within the same request window with `409 CONFLICT` if the original upload is still processing.
- Job retry creates a new job attempt and does not reuse the previous vector payloads until the new run succeeds.
- Indexing must be idempotent by `chunk_id`; rerunning a failed job must overwrite or upsert payloads for the same chunk ids.

### Failure and cleanup
- If extraction, chunking, embedding, or indexing fails, the job is marked `failed` and the document is marked `failed` after cleanup.
- Cleanup deletes partially written Qdrant points and transient file artifacts when possible.
- If cleanup fails, the system still records the original failure and surfaces cleanup failure details in `error_message` and `error.details.cleanup_failed = true`.

## Permission and Retrieval Rules

- `document_permissions` is authoritative for allowed roles.
- Qdrant payloads must mirror the allowed roles at index time using a normalized `allowed_roles` array.
- Retrieval must enforce role filtering in Qdrant and also re-check permissions from the database before returning final results.
- If permissions change after indexing, the system must update the document permission rows first and then reindex or update all chunk payloads so Qdrant payloads stay in sync.
- Unauthorized roles must never receive chunk text, citations, or evidence references for restricted documents.
- If a user loses access to a document, future retrievals must exclude the document immediately after permission sync completes.

## Acceptance Criteria

- A successful upload creates one document row, one or more permission rows, and one ingestion job row, then returns their identifiers.
- The upload API rejects unsupported, oversized, or empty files before ingestion starts.
- The document and job APIs return stable JSON shapes with status, timestamps, and failure fields.
- The pipeline advances through validate, persist, extract, chunk, embed, index, and finalize in that order.
- Successful ingestion leaves the document in `ready` and the job in `succeeded`.
- Failed ingestion leaves the document in `failed` and the job in `failed`, with machine-readable error code and human-readable error message.
- Permission filtering blocks unauthorized retrieval in both Qdrant and the final application response.
- Chunk payload metadata includes document identity, chunk identity, chunk order, optional page number, allowed roles, and effective date.
