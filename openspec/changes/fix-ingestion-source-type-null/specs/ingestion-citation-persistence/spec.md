## ADDED Requirements

### Requirement: Persist citations with spec-derived source type
The system SHALL resolve every citation's `source_type` in the following order: `chunk.type`, then `chunk.source_type`, then the hard default `text`, and SHALL persist the resulting value as non-null.

#### Scenario: New document ingestion derives source type from chunk type
- **WHEN** a newly uploaded document is ingested
- **THEN** each persisted citation SHALL use the `source_type` resolved from `chunk.type` when available

#### Scenario: Parser-provided source type is used as fallback only
- **WHEN** `chunk.type` is unavailable but `chunk.source_type` is available
- **THEN** the system SHALL use `chunk.source_type` as the fallback source type

#### Scenario: Hard default is applied when metadata is missing
- **WHEN** both `chunk.type` and `chunk.source_type` are unavailable
- **THEN** the system SHALL persist `source_type` as `text`

#### Scenario: Retry and resume use the same source type semantics
- **WHEN** an ingestion job is retried, resumed after crash, or reprocessed due to duplicate delivery
- **THEN** the system SHALL resolve `source_type` using the same priority order so the persisted citation semantics remain consistent

#### Scenario: Legacy fallback never overrides spec-derived value
- **WHEN** both spec-level metadata and legacy fields are available
- **THEN** the system SHALL prefer `chunk.type` over `chunk.source_type` and SHALL not let legacy fields override the spec-derived value

### Requirement: Citation persistence must be idempotent
The system SHALL make citation persistence idempotent for duplicate or retried ingestion execution using `document_id + chunk_id` as the stable uniqueness key.

#### Scenario: Duplicate citation insert does not create conflicting rows
- **WHEN** the same citation is processed more than once for the same document chunk
- **THEN** the persistence layer SHALL upsert or otherwise deduplicate the citation using `document_id + chunk_id`

#### Scenario: Concurrent workers resolve the same citation consistently
- **WHEN** two workers attempt to persist the same citation concurrently
- **THEN** the system SHALL avoid duplicate citation rows or integrity failures caused by the duplicate execution

### Requirement: Citation persistence failure shall fail the ingestion job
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

### Requirement: Remove unused legacy citation fields
The system SHALL not persist legacy citation fields that are no longer part of the active relational contract, including `source_text` and `chunk_index`.

#### Scenario: Citation persistence omits removed fields
- **WHEN** document ingestion creates citation rows
- **THEN** the database write SHALL not include `source_text` or `chunk_index`

#### Scenario: Citation records still remain traceable
- **WHEN** citations are retrieved after ingestion
- **THEN** the remaining persisted fields SHALL still be sufficient to identify the document chunk and citation source through the active contract
