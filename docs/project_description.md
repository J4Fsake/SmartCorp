# Project Description: SmartCorp Oracle

## Problem Statement
SmartCorp Oracle solves the problem of managing, searching, and answering questions from internal company documents across multiple formats such as PDF, DOCX, and Markdown.

The project is designed to help organizations:
- centralize internal knowledge
- reduce time spent searching for procedures and policies
- provide grounded answers with citations
- control access to sensitive documents based on user roles
- preserve conversation history for continuity and traceability

The system is especially important for enterprise workflows where users need fast answers to operational questions such as procedures, HR policies, and internal guidelines without hallucinated or unsupported responses.

## Target Users
Primary users include:
- `admin` users who manage documents, permissions, and system operations
- `manager` users who need to query and review internal knowledge
- `viewer` users or regular employees who search for answers in natural language

Most users are non-technical or only lightly technical. The UI should therefore be simple, guided, and resilient, with clear loading states, error handling, and easy citation navigation.

## Core Features (must-have)

### 1. Internal document ingestion
- Upload and process documents from supported formats
- Extract content reliably, including structured text and tables when possible
- Chunk documents into retrieval-friendly pieces
- Store document metadata and access control data

### 2. Knowledge search and answer generation
- Accept natural-language questions from users
- Run hybrid retrieval across vector and keyword indexes
- Filter retrieval results by role-based access permissions
- Rank relevant results before generating the final answer
- Return answers grounded in source content rather than unsupported output

### 3. Citation-based UX
- Show citations alongside answers
- Allow users to click a citation and open the original document content
- Keep source tracing visible and easy to verify

### 4. Conversation memory
- Preserve conversation history using `thread_id`
- Support follow-up questions in the same session context
- Maintain continuity across messages

### 5. Admin and access control
- Manage roles, users, and document permissions
- Restrict document visibility according to access rights
- Keep document, permission, and conversation data connected in the database

### 6. Web application experience
- Provide a clean chat interface using Next.js
- Include a document library or knowledge-base view
- Support loading, empty, and error states clearly

## Out of Scope (v1)
The first version does not need advanced optimization or edge-case-heavy capabilities such as:
- document versioning workflows
- automatic duplicate-file blocking via `file_hash`
- advanced `effective_date`-based context optimization for all retrieval paths
- complex self-correction loops beyond the core answer flow
- deep enterprise audit/reporting features beyond basic traceability

The focus for v1 is a useful, stable, and understandable internal knowledge assistant.

## Success Criteria
A feature is considered done when it meets the following criteria:

### Document ingestion
- A user can upload a supported document successfully
- The system extracts and stores its content and metadata
- The document becomes searchable after processing

### Question answering
- A user can ask a question in natural language
- The system returns a relevant answer based on internal documents
- The answer includes citations that point to source material

### Access control
- Users only see or retrieve documents allowed by their role
- Restricted content is not leaked through search or citations

### Conversation flow
- Follow-up questions preserve context within the same thread
- Conversation history is retained reliably

### UX quality
- The interface is understandable for non-technical users
- Loading and error states are visible and clear
- Citation navigation works smoothly

## Technical Constraints & Stack

### Frontend stack
- `Next.js` for the web application UI
- React-based components for chat, document library, and citation views
- Client-side interaction for search, chat, and document browsing

### Backend stack
- FastAPI for API services
- Python for backend orchestration and business logic
- Database-backed models for users, roles, documents, messages, and citations

### Retrieval and AI stack
- Qdrant as the vector database
- Hybrid search combining vector retrieval and keyword/BM25-style retrieval
- LLM orchestration for answering questions
- Reranking layer such as Cohere Rerank or BGE-Reranker

### Storage and processing
- Document storage for original file assets -> Cloudafare 
- Background or asynchronous processing for ingestion -> celery/redis
- Chunking and embedding pipeline before indexing -> OpenAI embedding model 

### Chunking strategy
- Use structure-aware chunking as the default, especially for PDFs and long-form documents with clear headings, sections, and tables.
- Prefer `chunk_by_title` or an equivalent section-aware splitter so chunks stay aligned with document structure instead of cutting arbitrarily by fixed token windows.
- Start with moderately sized chunks, roughly in the 1,500-2,500 character range, and tune based on retrieval quality and document density.
- Keep a soft upper bound on chunk size to avoid embedding overly long chunks that dilute relevance.
- Merge very small fragments into nearby chunks so short headings, captions, and isolated paragraphs do not become low-signal vectors.
- Preserve original content metadata for every chunk, including page number, section title, document id, access role, and source offsets when available.
- Treat tables and images as first-class content: store a textual representation or summary in the searchable chunk, while retaining the original table HTML or image payload in metadata.
- For documents without clear structure, fall back to recursive or semantic chunking with light overlap.
- Avoid one-size-fits-all chunking across all document types; choose the strategy based on the source format and content layout.

### Security and product constraints
- Role-based access control is mandatory
- Citations must be traceable to real source content
- Retrieval must respect permissions at query time
- The UI should remain simple enough for non-technical users

### Data model constraints
The schema should keep strong relationships between:
- users and roles
- documents and permissions
- messages and citations
- sessions/threads and conversation history

## Summary
SmartCorp Oracle is an internal AI knowledge assistant for enterprise document retrieval and policy answering. It focuses on grounded answers, role-aware search, citation transparency, and a simple user experience for non-technical users.
