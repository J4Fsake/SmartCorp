## Why

SmartCope needs a deterministic document ingestion flow that turns uploaded files into searchable, citable knowledge while preserving role-based access control. This change defines the v1 contract for upload, background processing, persistence, indexing, and retrieval metadata so implementation can proceed without guessing.

## What Changes

- Add an authenticated document upload API that accepts supported files and starts asynchronous ingestion.
- Persist document metadata, allowed roles, ingestion job state, and chunk-level traceability records.
- Enforce role-based visibility at upload, indexing, and retrieval time.
- Surface stable success and failure states for clients and operators.

## Scope

### In scope
- Upload validation and document creation.
- Permission persistence for allowed roles.
- Ingestion job tracking and retry of failed jobs.
- Extraction, chunking, embedding, indexing, citation, and evidence persistence.
- Qdrant payload filtering based on allowed roles.
- Document/job status APIs.

### Out of scope
- Per-user ACLs.
- Manual pipeline orchestration other than retrying a failed job.
- Historical analytics and observability dashboards.
- Retrieval redesign outside ingestion-related filtering.

## Capabilities

- `document-ingestion`: upload validation, document persistence, permission persistence, ingestion job tracking, extraction/chunking/embedding/indexing, citation traceability, and permission-aware retrieval metadata.

## Impact

- Backend API endpoints for upload, document status, and ingestion job status.
- Database tables for documents, permissions, ingestion jobs, citations, and evidence metadata.
- Background processing for extraction, chunking, embedding, indexing, and final status updates.
- Qdrant payload schema for chunk-level filtering and citation lookup.
