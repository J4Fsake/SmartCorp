# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# Project Instructions for AI Agents

<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:7510c1e2 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` for full workflow.

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim
bd close <id>         # Complete work; sync matching tasks.md checkboxes
bd sync               # Sync with git (session end)
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite or markdown TODO lists
- **Beads owns execution**; `tasks.md` is a mirror (see `AGENTS.md`)
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export.

## Session Completion

See **Landing the Plane** in `AGENTS.md` — full mandatory session-close protocol (quality gates, `bd sync`, `git push`).
<!-- END BEADS INTEGRATION -->

## Build & Test

```bash
# Backend tests
cd server && python -m pytest app/tests/ -q

# Single test file
cd server && python -m pytest app/tests/test_retrieval.py -q

# Full stack (recommended for local dev)
docker compose --env-file .env.docker up --build

# Infrastructure only (Qdrant + Redis), then run backend locally
docker compose up -d redis qdrant
```

### Local Dev Loop

```bash
# Terminal 1 — Backend
cd server
source smartcope/Scripts/activate   # Windows venv
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# Terminal 2 — Celery worker (needed for document ingestion)
cd server && source smartcope/Scripts/activate
celery -A app.core.celery_app.celery_app worker --loglevel=info -Q ingestion
# Windows: add -P solo --concurrency=1 if biliard PermissionError

# Terminal 3 — Frontend
cd client && pnpm dev   # http://localhost:3000
```

Health checks: `GET /healthz` → `{"status":"ok"}` | Qdrant: `http://localhost:6333`

## Architecture Overview

SmartCope is an agentic RAG system for enterprise internal Q&A with role-based document access and citation tracking.

**Stack**: Next.js frontend → FastAPI backend → LangGraph orchestration → Qdrant (hybrid vector+BM25) + PostgreSQL + Celery/Redis

### Data Flow

1. **Ingestion** (async via Celery): Upload → LlamaParse/Unstructured.io → Gemini embeddings → Qdrant + PostgreSQL
2. **Query**: Router agent (intent) → hybrid search with role filter → over-fetch → BGE reranker → LangGraph self-correction loop → cited response

### Retrieval Pipeline (ADR-002 through ADR-006)

- Permission gate filters by `role_allowed` payload in Qdrant **before** search
- Over-fetch 3× (`OVERFETCH_MULTIPLIER`) to compensate for PostgreSQL permission filtering
- BGE reranker sorts results; falls back gracefully (`RETRIEVAL_RERANKER=none`)
- Normalized score contract ensures consistency with reranker on/off
- Fallback confidence threshold (`CONFIDENCE_THRESHOLD_FALLBACK=0.70`) used if primary finds nothing

### Celery Queues

- `ingestion_heavy` — OCR/parsing, concurrency=1
- `ingestion_light` — embedding/metadata, concurrency=2
- `maintenance` — GC, versioning

### Key Environment Variables

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL (Neon recommended) |
| `JWT_ACCESS_SECRET`, `JWT_REFRESH_SECRET` | Auth |
| `GEMINI_API_KEY` | Embeddings (768-dim, `gemini-embedding-2`) |
| `OPENAI_API_KEY` | LLM for answer generation |
| `QDRANT_HOST` | Vector DB |
| `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | Redis |
| `RETRIEVAL_RERANKER` | `bge` or `none` |
| `CONFIDENCE_THRESHOLD` | Primary query threshold (default 0.55) |
| `INGESTION_MAX_PAGES_PER_BATCH` | Physical PDF parse batch size (default 5) |
| `INGESTION_RETRY_MAX_ATTEMPTS` | Worker-lost redelivery cap before terminal `failed` (default 3; not Celery autoretry) |
| `INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS` | Stale `processing` watchdog threshold (default 1800) |
| `INGESTION_WATCHDOG_SCAN_BATCH_SIZE` | Jobs scanned per watchdog run (default 100) |

Ingestion resilience ops (stall bound, scale-out RAM, Phase 2): see README §4.5 and ADR-0009.

Copy `.env.docker.example` → `.env.docker` and `server/.env.example` → `server/.env` to start.

## Critical Constraints

- **Embedding model is fixed at 768 dims**. Changing `GEMINI_EMBEDDING_*` requires re-ingesting all documents and recreating the Qdrant collection.
- **Always run `alembic upgrade head`** before starting FastAPI after any migration.
- **Windows Celery**: use `-P solo --concurrency=1` if `biliard` permission errors occur.
- Role-based access is enforced at three points: upload time, Qdrant payload filter, and PostgreSQL citation verification. Changes to access control must update all three.

## Architecture Decision Records

See `adr/` for durable decisions. Read the soundbite at the top of each file before reading the full doc. Key ADRs:

- `0001` — Core stack
- `0002` — Retrieval pipeline order with permission gate
- `0003` — Over-fetch strategy
- `0004` — Normalized score and fallback flag contract
- `0005` — Pluggable reranker (BGE default)
- `0006` — Backend RAG orchestration contract

## OpenSpec Workflow

For new features or architecture changes, follow the OpenSpec cycle defined in `AGENTS.md`:

1. `/opsx:propose "description"` → creates `openspec/changes/<id>/` with proposal, specs, design, tasks
2. Edit artifacts until user says **"Go!"**
3. `/openspec-to-beads <id>` → converts to Beads epic + tasks
4. Implement via `bd ready` loop
5. `/opsx:verify <id>` → `/opsx:archive <id>`

Read `openspec/AGENTS.md` for artifact schema and execution rules whenever a request involves planning, specs, or architectural changes.
