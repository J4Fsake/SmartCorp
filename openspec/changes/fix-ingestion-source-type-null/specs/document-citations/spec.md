## MODIFIED Requirements

### Requirement: Document citations must preserve required attribution fields
The system SHALL store citation records with all schema-required attribution fields populated, including `source_type`, so citations remain valid for downstream retrieval and auditing.

#### Scenario: Ingestion stores complete citation records
- **WHEN** document ingestion persists citations for a chunk
- **THEN** each citation SHALL include `source_type` and any other required attribution fields defined by the schema

#### Scenario: Invalid citation payloads are rejected before write
- **WHEN** a citation payload omits a required attribution field
- **THEN** the system SHALL prevent the database write and surface a validation or persistence error

### Requirement: Citation persistence must be idempotent under duplicate execution
The system SHALL avoid duplicate `document_citations` rows when the same chunk is processed more than once due to retry, resume, or concurrent worker execution, using `document_id + chunk_id` as the stable uniqueness key.

#### Scenario: Duplicate processing does not create duplicate citation rows
- **WHEN** the same citation is persisted repeatedly for the same document chunk
- **THEN** the system SHALL upsert or deduplicate the row using `document_id + chunk_id`

#### Scenario: Concurrent workers resolve the same citation consistently
- **WHEN** two workers attempt to persist the same citation at the same time
- **THEN** the system SHALL prevent duplicate citation rows or integrity failures caused by the race condition

### Requirement: Citation persistence failure must fail the ingestion job
The system SHALL mark the ingestion job as failed and record `last_error` when citation persistence fails after upstream writes succeed, while allowing partial state to remain for retry or overwrite cleanup.

#### Scenario: Citation failure keeps the ingestion job failed
- **WHEN** chunking, embedding, or vector persistence succeeds but citation persistence fails
- **THEN** the ingestion job SHALL be marked failed rather than completed

#### Scenario: Failure records job error state
- **WHEN** citation persistence cannot be completed
- **THEN** the system SHALL record `last_error` for the job so orchestration can retry or clean up deterministically

### Requirement: Legacy citation fields are no longer required
The system SHALL not require `source_text` or `chunk_index` to be stored in citation rows.

#### Scenario: Citation rows omit legacy fields
- **WHEN** the ingestion pipeline writes a citation row
- **THEN** the persisted row SHALL not depend on `source_text` or `chunk_index`

#### Scenario: Traceability remains intact without legacy fields
- **WHEN** a citation is inspected after ingestion
- **THEN** the active citation contract SHALL still provide enough information to identify the originating document chunk
