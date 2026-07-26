from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.model.document import Document
from app.model.ingestion_job import IngestionJob

logger = logging.getLogger(__name__)

JOB_STATUS_SUCCEEDED = "succeeded"


def parse_normalization_deployed_at(value: str | None) -> datetime | None:
    if value is None:
        return None
    raw = value.strip()
    if not raw:
        return None
    normalized = raw.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def compute_reingest_completion_pct(*, pending: int, total: int) -> float | None:
    if total <= 0:
        return 100.0
    completed = max(0, total - pending)
    return round((completed / total) * 100.0, 1)


def count_reingest_total_ready_documents(db: Session) -> int:
    return int(
        db.query(func.count(Document.id))
        .filter(Document.status == "ready", Document.deleted_at.is_(None))
        .scalar()
        or 0
    )


def count_reingest_pending_documents(db: Session) -> int:
    """Count ready documents still needing re-ingest under the normalization contract."""
    deployed_at = parse_normalization_deployed_at(get_settings().NORMALIZATION_DEPLOYED_AT)
    if deployed_at is None:
        return count_reingest_total_ready_documents(db)
    return _count_pending_since_normalization_deploy(db, deployed_at)


def _count_pending_since_normalization_deploy(db: Session, deployed_at: datetime) -> int:
    latest_succeeded = (
        db.query(
            IngestionJob.document_id.label("document_id"),
            func.max(IngestionJob.finished_at).label("last_finished_at"),
        )
        .filter(IngestionJob.status == JOB_STATUS_SUCCEEDED)
        .group_by(IngestionJob.document_id)
        .subquery()
    )

    pending = (
        db.query(func.count(Document.id))
        .outerjoin(latest_succeeded, Document.id == latest_succeeded.c.document_id)
        .filter(
            and_(Document.status == "ready", Document.deleted_at.is_(None)),
            or_(
                latest_succeeded.c.last_finished_at.is_(None),
                latest_succeeded.c.last_finished_at < deployed_at,
            ),
        )
        .scalar()
    )
    return int(pending or 0)


def get_reingest_metrics(db: Session) -> dict[str, int | float | None]:
    pending = count_reingest_pending_documents(db)
    total = count_reingest_total_ready_documents(db)
    return {
        "reingest_pending_count": pending,
        "reingest_total_ready_count": total,
        "reingest_completion_pct": compute_reingest_completion_pct(pending=pending, total=total),
    }


def log_reingest_pending_count(db: Session) -> dict[str, int | float | None]:
    metrics = get_reingest_metrics(db)
    logger.info("reingest_pending_count", extra=metrics)
    return metrics
