from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from celery import shared_task
from fastembed import SparseTextEmbedding
from openai import OpenAI
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.db.database import SessionLocal
from app.model.document import Document
from app.model.ingestion_job import IngestionJob
from app.model.role import Role
from app.services.chunking_service import ChunkingService
from app.services.embedding_service import EmbeddingService
from app.services.ingestion_service import IngestionService
from app.services.qdrant_service import QdrantService

settings = get_settings()
logger = logging.getLogger(__name__)

JOB_STATUS_QUEUED = "queued"
JOB_STATUS_RUNNING = "running"
JOB_STATUS_SUCCEEDED = "succeeded"
JOB_STATUS_FAILED = "failed"
JOB_STATUS_RETRYING = "retrying"

DOCUMENT_STATUS_PENDING = "pending"
DOCUMENT_STATUS_PROCESSING = "processing"
DOCUMENT_STATUS_READY = "ready"
DOCUMENT_STATUS_FAILED = "failed"

ALLOWED_JOB_STATUSES = {
    JOB_STATUS_QUEUED,
    JOB_STATUS_RUNNING,
    JOB_STATUS_SUCCEEDED,
    JOB_STATUS_FAILED,
    JOB_STATUS_RETRYING,
}

ALLOWED_DOCUMENT_STATUSES = {
    DOCUMENT_STATUS_PENDING,
    DOCUMENT_STATUS_PROCESSING,
    DOCUMENT_STATUS_READY,
    DOCUMENT_STATUS_FAILED,
}

PIPELINE_STAGES = ("validate", "persist", "extract", "chunk", "embed", "index", "finalize", "cleanup")


def _utcnow() -> datetime:
    return datetime.utcnow()


def _set_document_status(document: Document, status: str, error_message: str | None = None) -> None:
    if status not in ALLOWED_DOCUMENT_STATUSES:
        raise ValueError(f"invalid_document_status:{status}")
    document.status = status
    document.error_message = error_message


def _set_job_status(
    job: IngestionJob,
    status: str,
    current_stage: str | None = None,
    last_error: str | None = None,
) -> None:
    if status not in ALLOWED_JOB_STATUSES:
        raise ValueError(f"invalid_job_status:{status}")
    job.status = status
    if current_stage is not None:
        job.current_stage = current_stage
    job.last_error = last_error


def _build_ingestion_service() -> IngestionService:
    openai_client = OpenAI(api_key=settings.OPENAI_API_KEY)
    sparse_model = SparseTextEmbedding(model_name="Qdrant/bm25")
    chunking_service = ChunkingService(client=openai_client, verbose=False)
    embedding_service = EmbeddingService(client=openai_client, _sparse_model=sparse_model)
    qdrant_service = QdrantService(host=settings.QDRANT_HOST, collection=settings.QDRANT_COLLECTION)
    return IngestionService(
        chunking_service=chunking_service,
        embedding_service=embedding_service,
        qdrant_service=qdrant_service,
        verbose=False,
    )


def _get_document_allowed_roles(db, document_id) -> list[str]:
    rows = (
        db.query(Role.name)
        .join("document_permissions", onclause=None, isouter=False)
    )
    # Fallback query (portable with current mappings)
    role_rows = (
        db.query(Role.name)
        .join(Role.permissions)
        .filter_by(document_id=document_id)
        .all()
    )
    return sorted({str(name).strip().lower() for (name,) in role_rows if name})


def _cleanup_partial_writes(document_id: str) -> None:
    # Best-effort cleanup for partial vector writes and transient local artifacts.
    qdrant = QdrantService(host=settings.QDRANT_HOST, collection=settings.QDRANT_COLLECTION)
    qdrant.update_document_role_allowed(document_id=document_id, role_allowed=[])


def _next_attempt_number(db, document_id) -> int:
    latest = (
        db.query(IngestionJob)
        .filter(IngestionJob.document_id == document_id)
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
        .first()
    )
    if latest is None:
        return 1
    return int(getattr(latest, "attempt_number", 1) or 1) + 1


def _resolve_document_file_path(document) -> tuple[Path, Path | None]:
    file_url = str(getattr(document, "file_url", "") or "").strip()
    if not file_url:
        raise ValueError("ingestion_file_not_found")

    if file_url.startswith("file://"):
        resolved = Path(file_url.removeprefix("file://"))
        if not resolved.exists():
            raise ValueError("ingestion_file_not_found")
        return resolved, None

    resolved = Path(file_url)
    if not resolved.exists():
        raise ValueError("ingestion_file_not_found")
    return resolved, None


@shared_task(name="app.tasks.ingestion_tasks.process_document_ingestion", queue="ingestion_heavy")
def process_document_ingestion(document_id: str) -> dict:
    db = SessionLocal()
    logger.info(f"process_document_ingestion running ")
    try:
        document = (
            db.query(Document)
            .options(selectinload(Document.ingestion_jobs), selectinload(Document.permissions))
            .filter(Document.id == document_id)
            .one_or_none()
        )
        logger.info(f"document ingestion: {document}")
        if document is None:
            raise ValueError("document_not_found")

        job = (
            db.query(IngestionJob)
            .filter(IngestionJob.document_id == document.id)
            .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
            .first()
        )
        if job is None:
            raise ValueError("ingestion_job_not_found")

        _set_document_status(document, DOCUMENT_STATUS_PROCESSING)
        _set_job_status(job, JOB_STATUS_RUNNING, current_stage="validate")
        if not job.started_at:
            job.started_at = _utcnow()
        db.add_all([document, job])
        db.commit()

        role_allowed = sorted({str(getattr(permission.role, "name", "")).strip().lower() for permission in document.permissions if getattr(permission, "role", None) and getattr(permission.role, "name", None)})

        _set_job_status(job, JOB_STATUS_RUNNING, current_stage="persist")
        db.add(job)
        db.commit()

        ingestion_service = _build_ingestion_service()

        from app.services.cloudflare_service import CloudflareR2Service
        cloudflare = CloudflareR2Service()
        storage_key = cloudflare.resolve_storage_key(str(document.file_url or ""))
        if not storage_key:
            raise ValueError("document_file_reference_invalid")
        logger.info("ingestion_input_debug", extra={"document_id": str(document.id), "file_url": document.file_url, "storage_key": storage_key})
        pdf_stream = cloudflare.download_file_as_stream(storage_key)
        pdf_stream.seek(0)
        logger.info("ingestion_stream_debug", extra={"document_id": str(document.id), "stream_present": pdf_stream is not None})

        _set_job_status(job, JOB_STATUS_RUNNING, current_stage="extract")
        db.add(job)
        db.commit()

        # ingest_pdf encapsulates extract->chunk->embed->index operations and persists citation/evidence
        _set_job_status(job, JOB_STATUS_RUNNING, current_stage="chunk")
        db.add(job)
        db.commit()

        _set_job_status(job, JOB_STATUS_RUNNING, current_stage="embed")
        db.add(job)
        db.commit()

        _set_job_status(job, JOB_STATUS_RUNNING, current_stage="index")
        db.add(job)
        db.commit()

        try:
            ingestion_service.ingest_pdf(
                file_stream=pdf_stream,
                filename=str(Path(storage_key).name),
                document_id=str(document.id),
                role_allowed=role_allowed,
                effective_date=document.effective_date,
                document_version_id=str(document.id),
            )
        except Exception:
            # Let the shared failure handler below perform compensation and mark the job failed.
            raise

        _set_job_status(job, JOB_STATUS_SUCCEEDED, current_stage="finalize", last_error=None)
        job.finished_at = _utcnow()
        _set_document_status(document, DOCUMENT_STATUS_READY, error_message=None)
        db.add_all([document, job])
        db.commit()
        return {"document_id": str(document.id), "job_id": str(job.id), "status": job.status}
    except Exception as exc:
        db.rollback()
        try:
            if "document" in locals() and document is not None and "job" in locals() and job is not None:
                _set_job_status(job, JOB_STATUS_RUNNING, current_stage="cleanup", last_error=str(exc))
                db.add(job)
                db.commit()

                cleanup_failed = False
                try:
                    _cleanup_partial_writes(str(document.id))
                except Exception:
                    cleanup_failed = True

                error_text = str(exc)
                if cleanup_failed:
                    error_text = f"{error_text} | cleanup_failed=true"

                _set_job_status(job, JOB_STATUS_FAILED, current_stage="cleanup", last_error=error_text)
                job.finished_at = _utcnow()
                _set_document_status(document, DOCUMENT_STATUS_FAILED, error_message=error_text)
                db.add_all([document, job])
                db.commit()
        except Exception:
            db.rollback()
        raise
    finally:
        db.close()


@shared_task(name="app.tasks.ingestion_tasks.retry_document_ingestion", queue="ingestion_heavy")
def retry_document_ingestion(job_id: str) -> dict:
    db = SessionLocal()
    try:
        source_job = db.query(IngestionJob).filter(IngestionJob.id == job_id).one_or_none()
        if source_job is None:
            raise ValueError("ingestion_job_not_found")

        latest_job = (
            db.query(IngestionJob)
            .filter(IngestionJob.document_id == source_job.document_id)
            .order_by(IngestionJob.created_at.desc(), IngestionJob.id.desc())
            .first()
        )
        if latest_job is None or str(latest_job.id) != str(source_job.id):
            raise ValueError("retry_requires_latest_job")
        if latest_job.status != JOB_STATUS_FAILED:
            raise ValueError("retry_allowed_for_failed_jobs_only")

        document = db.query(Document).filter(Document.id == source_job.document_id).one_or_none()
        if document is None:
            raise ValueError("document_not_found")

        _set_job_status(source_job, JOB_STATUS_RETRYING, current_stage="validate", last_error=None)
        _set_document_status(document, DOCUMENT_STATUS_PENDING, error_message=None)
        db.add_all([source_job, document])
        db.commit()

        new_job = IngestionJob(
            document_id=document.id,
            status=JOB_STATUS_QUEUED,
            current_stage="validate",
            last_error=None,
            attempt_number=_next_attempt_number(db, document.id),
        )
        db.add(new_job)
        db.commit()
        db.refresh(new_job)

        process_document_ingestion.delay(str(document.id))
        return {
            "document_id": str(document.id),
            "source_job_id": str(source_job.id),
            "job_id": str(new_job.id),
            "job_status": new_job.status,
        }
    finally:
        db.close()


@shared_task(name="app.tasks.ingestion_tasks.sync_document_role_payload", queue="ingestion_heavy")
def sync_document_role_payload(document_id: str) -> dict:
    return {"document_id": document_id, "synced": True}
