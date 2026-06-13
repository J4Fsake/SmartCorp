# 0001. SmartCope core architecture stack

- Status: accepted
- Date: 2026-06-10

## Context

SmartCope (SmartCorp Oracle) is an internal enterprise knowledge assistant for document ingestion, retrieval, and citation-based Q&A. The system must preserve source traceability, enforce role-based access control, and stay intentionally simple in v1.

## Decision

Adopt the following durable architecture:

- **Frontend**: Next.js with React components for chat, document library, and citation views.
- **Backend**: FastAPI (Python) with database-backed models for users, roles, documents, messages, and citations.
- **Vector retrieval**: Qdrant with hybrid search (dense embeddings + sparse BM25-style retrieval).
- **Embeddings**: OpenAI/Gemini embedding models aligned between ingestion and retrieval.
- **Async processing**: Celery + Redis for background ingestion; original files in Cloudflare-backed object storage.
- **LLM orchestration**: External LLM for answer generation with explicit citation contracts.
- **Access control**: Role-based permissions enforced at upload, retrieval, and citation time — not per-user ACL in v1.
- **Chunking**: Structure-aware chunking (~1,500–2,500 characters) with metadata (page, section, document id, access role, offsets).

## Consequences

- New capabilities should extend this stack rather than introduce parallel stores or frameworks without an ADR superseding this decision.
- Retrieval and ingestion must share embedding model and dimensionality contracts.
- Permission safety takes priority over speculative optimizations.
- UI concerns remain separate from backend retrieval/RAG orchestration services.
