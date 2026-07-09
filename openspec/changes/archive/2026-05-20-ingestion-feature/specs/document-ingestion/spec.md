## ADDED Requirements

### Requirement: Authorized document upload
The system SHALL allow authenticated users to upload supported documents for ingestion only when the request includes at least one permitted role.

#### Scenario: Permitted user uploads a document
- **WHEN** an authenticated user submits a supported file with a non-empty `allowed_roles` list
- **THEN** the system SHALL accept the upload, create one document record, create one ingestion job record, create one or more permission rows, and enqueue asynchronous processing

#### Scenario: Unauthorized user uploads a document
- **WHEN** an unauthenticated user submits a file
- **THEN** the system SHALL reject the request with `UNAUTHORIZED` and SHALL NOT create a document or ingestion job

#### Scenario: Missing roles are rejected
- **WHEN** an authenticated user submits a supported file without `allowed_roles`
- **THEN** the system SHALL reject the request with `VALIDATION_FAILED` and SHALL NOT create a document or ingestion job

### Requirement: Document metadata persistence
The system SHALL persist document metadata including filename, mime type, file size, storage path, owner, uploader, effective date, allowed roles, and timestamps.

#### Scenario: Metadata is stored on upload
- **WHEN** a document is successfully uploaded
- **THEN** the system SHALL store the required metadata for the document record

### Requirement: Upload validation
The system SHALL reject unsupported, oversized, and empty uploads before creating any document or job record.

#### Scenario: Unsupported file type is rejected
- **WHEN** a user uploads a file whose mime type and extension are not in the supported list
- **THEN** the system SHALL reject the request with `UNSUPPORTED_FILE_TYPE`

#### Scenario: File too large is rejected
- **WHEN** a user uploads a file larger than 25 MB
- **THEN** the system SHALL reject the request with `FILE_TOO_LARGE`

#### Scenario: Empty file is rejected
- **WHEN** a user uploads a file with zero bytes
- **THEN** the system SHALL reject the request with `EMPTY_FILE`

### Requirement: Automated ingestion pipeline
The system SHALL process uploaded documents through validation, persistence, extraction, chunking, embedding, indexing, evidence persistence, citation persistence, and finalization without manual intervention.

#### Scenario: Ingestion runs after upload
- **WHEN** the system accepts a document for ingestion
- **THEN** it SHALL run the pipeline steps in order and prepare the document for retrieval

### Requirement: Document status tracking
The system SHALL update document status through the states `pending`, `processing`, `ready`, and `failed`.

#### Scenario: Successful ingestion completes
- **WHEN** all ingestion steps finish successfully
- **THEN** the system SHALL set the document status to `ready`

#### Scenario: Ingestion fails
- **WHEN** an extraction, chunking, embedding, indexing, or cleanup step fails irrecoverably
- **THEN** the system SHALL set the document status to `failed` and store a failure code and failure message

### Requirement: Ingestion job tracking
The system SHALL create and maintain an ingestion job record with document reference, current stage, status, error details, attempt number, and timestamps.

#### Scenario: Job is created for ingestion
- **WHEN** a document upload is accepted
- **THEN** the system SHALL create an ingestion job linked to the document

#### Scenario: Job records failure details
- **WHEN** a pipeline step fails
- **THEN** the system SHALL store the failure code, failure message, and failing stage in the job record

### Requirement: Retry failed ingestion
The system SHALL allow retry only for failed ingestion jobs and SHALL create a new job attempt for the same document.

#### Scenario: Failed job is retried
- **WHEN** a user retries a failed ingestion job
- **THEN** the system SHALL create a new ingestion job attempt and re-run the pipeline

#### Scenario: Non-failed job cannot be retried
- **WHEN** a user retries a job whose status is not `failed`
- **THEN** the system SHALL reject the request with `CONFLICT`

### Requirement: Retrieval-ready indexing metadata
The system SHALL store retrieval metadata for each chunk, including document identifier, chunk identifier, chunk index, page number when available, effective date, source filename, content hash, and allowed roles.

#### Scenario: Indexed chunk retains source metadata
- **WHEN** the system indexes a document chunk
- **THEN** it SHALL persist metadata needed to retrieve and cite the source chunk later

### Requirement: Citation traceability
The system SHALL preserve sufficient source information so answers can cite the originating document and chunk.

#### Scenario: Citation data is available after ingestion
- **WHEN** a document has been ingested successfully
- **THEN** the system SHALL be able to associate future answers with the document source metadata

### Requirement: Access-controlled retrieval
The system SHALL only return searchable or citable content to users whose roles are permitted to access the underlying document.

#### Scenario: Allowed role searches a document
- **WHEN** a user with a permitted role searches for content from a document
- **THEN** the system SHALL include that document in retrieval results

#### Scenario: Disallowed role searches a document
- **WHEN** a user without permission searches for content from a restricted document
- **THEN** the system SHALL exclude that document from retrieval results and SHALL NOT return chunk text, citations, or evidence references

### Requirement: Clear failure feedback
The system SHALL provide a stable error response shape for upload and ingestion failures.

#### Scenario: Upload failure is visible
- **WHEN** an upload cannot be completed
- **THEN** the system SHALL return an error object with `code`, `message`, and optional `details`

#### Scenario: Pipeline failure is visible
- **WHEN** ingestion processing fails after upload
- **THEN** the system SHALL expose the failure state and error details to authorized users
