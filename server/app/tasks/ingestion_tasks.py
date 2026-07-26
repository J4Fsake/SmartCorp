from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from celery import shared_task
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.db.database import SessionLocal
from app.model.document import Document
from app.model.ingestion_job import IngestionJob
from app.model.ingestion_job_stage import IngestionJobStage
from app.model.role import Role
from app.services.chunking_service import ChunkingService
from app.services.embedding_factory import build_embedding_service
from app.services.ingestion_service import IngestionService
from app.services.ingestion_worker_lost_counter import (
    WorkerLostCounterUnavailable,
    delete_worker_lost_counter,
    get_worker_lost_count,
    increment_worker_lost_redelivery,
)
from app.services.qdrant_service import QdrantService, delete_document_qdrant_payload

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

DELETE_AT_START_DOCUMENT_STATUSES = {
    DOCUMENT_STATUS_PENDING,
    DOCUMENT_STATUS_PROCESSING,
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
    job.updated_at = _utcnow()


def _touch_job_progress(db, job: IngestionJob, stage: str) -> None:
    _set_job_status(job, JOB_STATUS_RUNNING, current_stage=stage)
    db.add(job)
    db.commit()


def _record_extract_stage_output(db, job: IngestionJob, payload: dict) -> None:
    """Persist route/timing summary on ingestion_job_stages for ops debugging."""
    stage = (
        db.query(IngestionJobStage)
        .filter(IngestionJobStage.job_id == job.id, IngestionJobStage.stage_name == "extract")
        .first()
    )
    if stage is None:
        stage = IngestionJobStage(
            job_id=job.id,
            stage_name="extract",
            status="completed",
            attempt=1,
        )
        db.add(stage)
    stage.status = "completed"
    stage.output_json = json.dumps(payload, default=str)
    stage.completed_at = _utcnow()
    stage.duration_ms = int(payload.get("stage_timings", {}).get("pdf_read_ms", 0) or 0)
    db.add(stage)


def _build_ingestion_service() -> IngestionService:
    chunking_service = ChunkingService(client=None, verbose=False)
    embedding_service = build_embedding_service()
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
    delete_document_qdrant_payload(document_id)


def _best_effort_delete_worker_lost_counter(document_id: str) -> None:
    try:
        delete_worker_lost_counter(document_id)
    except WorkerLostCounterUnavailable:
        logger.warning(
            "worker_lost_counter_delete_failed",
            extra={"document_id": document_id},
        )


def _fail_preflight_worker_lost(
    db,
    document: Document,
    job: IngestionJob,
    error_text: str,
) -> dict:
    """Mark terminal failed and return (ack) without running heavy work."""
    _set_document_status(document, DOCUMENT_STATUS_FAILED, error_message=error_text)
    _set_job_status(job, JOB_STATUS_FAILED, current_stage="validate", last_error=error_text)
    job.finished_at = _utcnow()
    db.add_all([document, job])
    db.commit()
    return {
        "document_id": str(document.id),
        "job_id": str(job.id),
        "status": job.status,
        "worker_lost_preflight": True,
    }


def _task_is_redelivered(task) -> bool:
    return bool(task.request.delivery_info.get("redelivered"))


def _delivery_cap_exceeded_result(
    db,
    document: Document,
    job: IngestionJob,
    *,
    count: int,
    max_attempts: int,
    fresh_delivery: bool = False,
) -> dict:
    error_text = f"worker_lost: delivery_cap_exceeded count={count} max={max_attempts}"
    logger.warning(
        "worker_lost_delivery_cap_exceeded",
        extra={
            "document_id": str(document.id),
            "count": count,
            "max_attempts": max_attempts,
            "fresh_delivery": fresh_delivery,
        },
    )
    return _fail_preflight_worker_lost(db, document, job, error_text)


def _check_worker_lost_redelivery_cap(
    db,
    document: Document,
    job: IngestionJob,
    *,
    is_redelivered: bool,
) -> dict | None:
    """INCR on redelivery; fail-fast when over cap or Redis is unavailable."""
    doc_id = str(document.id)
    max_attempts = settings.INGESTION_RETRY_MAX_ATTEMPTS

    if not is_redelivered:
        try:
            count = get_worker_lost_count(doc_id)
        except WorkerLostCounterUnavailable:
            # First delivery: Redis down → proceed per D2 (no INCR on first delivery).
            return None
        if count > max_attempts:
            return _delivery_cap_exceeded_result(
                db, document, job, count=count, max_attempts=max_attempts, fresh_delivery=True
            )
        return None

    try:
        count = increment_worker_lost_redelivery(doc_id)
    except WorkerLostCounterUnavailable:
        error_text = "worker_lost: counter_redis_unavailable"
        logger.error("worker_lost_counter_unavailable", extra={"document_id": doc_id})
        return _fail_preflight_worker_lost(db, document, job, error_text)

    if count > max_attempts:
        return _delivery_cap_exceeded_result(
            db, document, job, count=count, max_attempts=max_attempts
        )

    return None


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


@shared_task(
    name="app.tasks.ingestion_tasks.process_document_ingestion",
    queue="ingestion_heavy",
    acks_late=True,
    reject_on_worker_lost=True,
    bind=True,
)
def process_document_ingestion(self, document_id: str) -> dict:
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

        is_redelivered = _task_is_redelivered(self)
        preflight_result = _check_worker_lost_redelivery_cap(
            db,
            document,
            job,
            is_redelivered=is_redelivered,
        )
        if preflight_result is not None:
            return preflight_result

        initial_document_status = document.status
        if initial_document_status in DELETE_AT_START_DOCUMENT_STATUSES:
            delete_document_qdrant_payload(str(document.id))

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

        try:
            ingest_result = ingestion_service.ingest_pdf(
                file_stream=pdf_stream,
                filename=str(Path(storage_key).name),
                document_id=str(document.id),
                role_allowed=role_allowed,
                effective_date=document.effective_date,
                document_version_id=str(document.id),
                on_progress=lambda stage: _touch_job_progress(db, job, stage),
            )
        except Exception:
            # Let the shared failure handler below perform compensation and mark the job failed.
            raise

        route_plan = ingest_result.get("route_plan") or {}
        stage_timings = ingest_result.get("stage_timings") or {}
        extract_debug = {
            "route_plan": route_plan,
            "stage_timings": stage_timings,
            "correlation_id": ingest_result.get("correlation_id"),
        }
        logger.info(
            "ingestion_route_summary",
            extra={
                "document_id": str(document.id),
                "job_id": str(job.id),
                "route_counts": route_plan.get("route_counts"),
                "batch_count": route_plan.get("batch_count"),
                "strategy_per_batch": route_plan.get("strategy_per_batch"),
                "stage_timings": stage_timings,
            },
        )
        _record_extract_stage_output(db, job, extract_debug)
        db.commit()

        _set_job_status(job, JOB_STATUS_SUCCEEDED, current_stage="finalize", last_error=None)
        job.finished_at = _utcnow()
        _set_document_status(document, DOCUMENT_STATUS_READY, error_message=None)
        db.add_all([document, job])
        db.commit()
        _best_effort_delete_worker_lost_counter(str(document.id))
        return {
            "document_id": str(document.id),
            "job_id": str(job.id),
            "status": job.status,
            "route_plan": route_plan,
            "stage_timings": stage_timings,
        }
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
                _best_effort_delete_worker_lost_counter(str(document.id))
        except Exception:
            db.rollback()
        raise
    finally:
        db.close()


def _stale_processing_error_text(timeout_seconds: int) -> str:
    return (
        f"stale_processing_timeout: job heartbeat exceeded "
        f"INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS={timeout_seconds}"
    )


def _find_stale_processing_jobs(db, *, now: datetime | None = None, batch_size: int | None = None):
    """Documents stuck in processing with a running job past the heartbeat timeout."""
    now = now or _utcnow()
    timeout_seconds = settings.INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS
    cutoff = now - timedelta(seconds=timeout_seconds)
    limit = batch_size if batch_size is not None else settings.INGESTION_WATCHDOG_SCAN_BATCH_SIZE
    return (
        db.query(Document, IngestionJob)
        .join(IngestionJob, IngestionJob.document_id == Document.id)
        .filter(Document.status == DOCUMENT_STATUS_PROCESSING)
        .filter(IngestionJob.status == JOB_STATUS_RUNNING)
        .filter(IngestionJob.updated_at < cutoff)
        .order_by(IngestionJob.updated_at.asc())
        .limit(limit)
        .all()
    )


def _fail_stale_ingestion_job(db, document: Document, job: IngestionJob, error_text: str) -> None:
    doc_id = str(document.id)
    cleanup_failed = False
    try:
        _cleanup_partial_writes(doc_id)
    except Exception:
        cleanup_failed = True

    if cleanup_failed:
        error_text = f"{error_text} | cleanup_failed=true"

    _set_job_status(job, JOB_STATUS_FAILED, current_stage="cleanup", last_error=error_text)
    job.finished_at = _utcnow()
    _set_document_status(document, DOCUMENT_STATUS_FAILED, error_message=error_text)
    db.add_all([document, job])
    db.commit()
    _best_effort_delete_worker_lost_counter(doc_id)


@shared_task(
    name="app.tasks.ingestion_tasks.reconcile_stale_ingestion_jobs",
    queue="maintenance",
)
def reconcile_stale_ingestion_jobs() -> dict:
    """Fail ingestion jobs stuck in processing without a recent heartbeat."""
    db = SessionLocal()
    timeout_seconds = settings.INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS
    error_text = _stale_processing_error_text(timeout_seconds)
    reconciled: list[str] = []
    try:
        stale_rows = _find_stale_processing_jobs(db)
        for document, job in stale_rows:
            doc_id = str(document.id)
            logger.warning(
                "stale_ingestion_job_reconciled",
                extra={
                    "document_id": doc_id,
                    "job_id": str(job.id),
                    "job_updated_at": job.updated_at.isoformat() if job.updated_at else None,
                    "timeout_seconds": timeout_seconds,
                },
            )
            _fail_stale_ingestion_job(db, document, job, error_text)
            reconciled.append(doc_id)
        return {
            "reconciled_count": len(reconciled),
            "document_ids": reconciled,
            "timeout_seconds": timeout_seconds,
        }
    finally:
        db.close()


@shared_task(name="app.tasks.ingestion_tasks.sync_document_role_payload", queue="ingestion_heavy")
def sync_document_role_payload(document_id: str) -> dict:
    return {"document_id": document_id, "synced": True}
