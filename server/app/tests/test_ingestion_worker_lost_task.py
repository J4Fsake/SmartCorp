"""Task-layer tests for worker-lost redelivery cap (tasks.md §6.1, 6.4, 6.7)."""

from __future__ import annotations

import uuid
from datetime import datetime
from io import BytesIO
from unittest.mock import MagicMock, patch

import pytest

from app.model.document import Document
from app.model.ingestion_job import IngestionJob
from app.services.ingestion_worker_lost_counter import WorkerLostCounterUnavailable
from app.tasks.ingestion_tasks import (
    _check_worker_lost_redelivery_cap,
    process_document_ingestion,
)


class _FakeQuery:
    def __init__(self, *, document=None, job=None):
        self._document = document
        self._job = job

    def options(self, *_args, **_kwargs):
        return self

    def filter(self, *_args, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def one_or_none(self):
        return self._document

    def first(self):
        return self._job


class FakeSession:
    def __init__(self, document: Document, job: IngestionJob):
        self.document = document
        self.job = job
        self.committed = False

    def query(self, model):
        name = getattr(model, "__name__", str(model))
        if name == "Document":
            return _FakeQuery(document=self.document)
        if name == "IngestionJob":
            return _FakeQuery(job=self.job)
        raise AssertionError(f"unexpected query model: {name}")

    def add(self, _obj):
        return None

    def add_all(self, _objs):
        return None

    def commit(self):
        self.committed = True

    def rollback(self):
        return None

    def close(self):
        return None


@pytest.fixture
def document_and_job():
    doc_id = uuid.uuid4()
    job_id = uuid.uuid4()
    document = Document(
        id=doc_id,
        user_id=uuid.uuid4(),
        filename="test.pdf",
        file_url="r2://bucket/test.pdf",
        status="pending",
    )
    document.permissions = []
    job = IngestionJob(
        id=job_id,
        document_id=doc_id,
        correlation_id=str(doc_id),
        status="queued",
        created_at=datetime.utcnow(),
    )
    return document, job


@pytest.fixture
def fake_db(document_and_job):
    document, job = document_and_job
    return FakeSession(document, job)


def _run_task(*, document_id: str, redelivered: bool):
    with patch(
        "app.tasks.ingestion_tasks._task_is_redelivered",
        return_value=redelivered,
    ):
        return process_document_ingestion.run(document_id)


def test_check_worker_lost_skips_incr_on_first_delivery(fake_db, document_and_job):
    document, job = document_and_job
    with patch(
        "app.tasks.ingestion_tasks.increment_worker_lost_redelivery",
    ) as mock_incr, patch(
        "app.tasks.ingestion_tasks.get_worker_lost_count",
        return_value=0,
    ):
        result = _check_worker_lost_redelivery_cap(
            fake_db, document, job, is_redelivered=False
        )

    assert result is None
    mock_incr.assert_not_called()


def test_check_worker_lost_fails_when_counter_already_over_cap_on_fresh_delivery(
    fake_db, document_and_job
):
    document, job = document_and_job
    with patch(
        "app.tasks.ingestion_tasks.get_worker_lost_count",
        return_value=4,
    ), patch(
        "app.tasks.ingestion_tasks.settings.INGESTION_RETRY_MAX_ATTEMPTS",
        3,
    ):
        result = _check_worker_lost_redelivery_cap(
            fake_db, document, job, is_redelivered=False
        )

    assert result is not None
    assert result["worker_lost_preflight"] is True
    assert document.status == "failed"
    assert "worker_lost" in (document.error_message or "")
    assert job.status == "failed"
    assert "worker_lost" in (job.last_error or "")


def test_check_worker_lost_fails_on_redelivery_over_cap(fake_db, document_and_job):
    document, job = document_and_job
    with patch(
        "app.tasks.ingestion_tasks.increment_worker_lost_redelivery",
        return_value=4,
    ), patch(
        "app.tasks.ingestion_tasks.settings.INGESTION_RETRY_MAX_ATTEMPTS",
        3,
    ):
        result = _check_worker_lost_redelivery_cap(
            fake_db, document, job, is_redelivered=True
        )

    assert result is not None
    assert "worker_lost: delivery_cap_exceeded" in (document.error_message or "")


def test_check_worker_lost_redis_down_on_redelivery_fails_closed(fake_db, document_and_job):
    document, job = document_and_job
    with patch(
        "app.tasks.ingestion_tasks.increment_worker_lost_redelivery",
        side_effect=WorkerLostCounterUnavailable("down"),
    ):
        result = _check_worker_lost_redelivery_cap(
            fake_db, document, job, is_redelivered=True
        )

    assert result is not None
    assert document.status == "failed"
    assert "worker_lost: counter_redis_unavailable" in (document.error_message or "")


def test_check_worker_lost_redis_down_on_first_delivery_proceeds(fake_db, document_and_job):
    document, job = document_and_job
    with patch(
        "app.tasks.ingestion_tasks.get_worker_lost_count",
        side_effect=WorkerLostCounterUnavailable("down"),
    ):
        result = _check_worker_lost_redelivery_cap(
            fake_db, document, job, is_redelivered=False
        )

    assert result is None


@patch("app.tasks.ingestion_tasks.SessionLocal")
@patch("app.tasks.ingestion_tasks.delete_document_qdrant_payload")
@patch("app.tasks.ingestion_tasks._build_ingestion_service")
@patch("app.services.cloudflare_service.CloudflareR2Service")
def test_delivery_cap_redelivery_fails_before_download(
    mock_cloudflare_cls,
    mock_build_service,
    mock_delete_qdrant,
    mock_session_local,
    document_and_job,
):
    """§6.1 — 4th redelivery fails before download; no partition/ingest; returns without raise."""
    document, job = document_and_job
    fake_db = FakeSession(document, job)
    mock_session_local.return_value = fake_db

    mock_cloudflare = MagicMock()
    mock_cloudflare_cls.return_value = mock_cloudflare

    mock_service = MagicMock()
    mock_build_service.return_value = mock_service

    with patch(
        "app.tasks.ingestion_tasks.increment_worker_lost_redelivery",
        return_value=4,
    ), patch(
        "app.tasks.ingestion_tasks.settings.INGESTION_RETRY_MAX_ATTEMPTS",
        3,
    ):
        result = _run_task(document_id=str(document.id), redelivered=True)

    assert result["worker_lost_preflight"] is True
    assert document.status == "failed"
    assert "worker_lost" in (document.error_message or "")
    assert "worker_lost" in (job.last_error or "")
    mock_delete_qdrant.assert_not_called()
    mock_cloudflare.download_file_as_stream.assert_not_called()
    mock_service.ingest_pdf.assert_not_called()


@patch("app.tasks.ingestion_tasks.SessionLocal")
@patch("app.tasks.ingestion_tasks.delete_document_qdrant_payload")
@patch("app.tasks.ingestion_tasks._build_ingestion_service")
@patch("app.services.cloudflare_service.CloudflareR2Service")
def test_fresh_delivery_blocked_when_counter_exceeds_cap(
    mock_cloudflare_cls,
    mock_build_service,
    mock_delete_qdrant,
    mock_session_local,
    document_and_job,
):
    """Manual re-enqueue after cap is blocked while Redis counter remains over max."""
    document, job = document_and_job
    document.status = "failed"
    fake_db = FakeSession(document, job)
    mock_session_local.return_value = fake_db

    with patch(
        "app.tasks.ingestion_tasks.get_worker_lost_count",
        return_value=4,
    ), patch(
        "app.tasks.ingestion_tasks.settings.INGESTION_RETRY_MAX_ATTEMPTS",
        3,
    ):
        result = _run_task(document_id=str(document.id), redelivered=False)

    assert result["worker_lost_preflight"] is True
    mock_delete_qdrant.assert_not_called()
    mock_cloudflare_cls.return_value.download_file_as_stream.assert_not_called()
    mock_build_service.return_value.ingest_pdf.assert_not_called()


@patch("app.tasks.ingestion_tasks.SessionLocal")
@patch("app.tasks.ingestion_tasks.delete_document_qdrant_payload")
@patch("app.tasks.ingestion_tasks._cleanup_partial_writes")
@patch("app.tasks.ingestion_tasks._build_ingestion_service")
@patch("app.services.cloudflare_service.CloudflareR2Service")
def test_catchable_failure_deletes_counter(
    mock_cloudflare_cls,
    mock_build_service,
    mock_cleanup,
    mock_delete_qdrant,
    mock_session_local,
    document_and_job,
):
    """§6.4 — catchable failure deletes counter so a later enqueue can proceed."""
    document, job = document_and_job
    fake_db = FakeSession(document, job)
    mock_session_local.return_value = fake_db

    mock_cloudflare = MagicMock()
    mock_cloudflare.resolve_storage_key.return_value = "uploads/test.pdf"
    mock_cloudflare.download_file_as_stream.return_value = BytesIO(b"%PDF-1.4")
    mock_cloudflare_cls.return_value = mock_cloudflare

    mock_service = MagicMock()
    mock_service.ingest_pdf.side_effect = RuntimeError("parse boom")
    mock_build_service.return_value = mock_service

    with patch(
        "app.tasks.ingestion_tasks.get_worker_lost_count",
        return_value=0,
    ), patch(
        "app.tasks.ingestion_tasks.delete_worker_lost_counter",
    ) as mock_delete_counter:
        with pytest.raises(RuntimeError, match="parse boom"):
            _run_task(document_id=str(document.id), redelivered=False)

    mock_delete_counter.assert_called_once_with(str(document.id))
    assert document.status == "failed"


@patch("app.tasks.ingestion_tasks.SessionLocal")
@patch("app.tasks.ingestion_tasks.delete_document_qdrant_payload")
@patch("app.tasks.ingestion_tasks._build_ingestion_service")
@patch("app.services.cloudflare_service.CloudflareR2Service")
def test_redis_down_on_redelivery_fails_without_ingest(
    mock_cloudflare_cls,
    mock_build_service,
    mock_delete_qdrant,
    mock_session_local,
    document_and_job,
):
    """§6.7 — Redis error at INCR marks failed; no download or ingest."""
    document, job = document_and_job
    fake_db = FakeSession(document, job)
    mock_session_local.return_value = fake_db

    with patch(
        "app.tasks.ingestion_tasks.increment_worker_lost_redelivery",
        side_effect=WorkerLostCounterUnavailable("down"),
    ):
        result = _run_task(document_id=str(document.id), redelivered=True)

    assert result["worker_lost_preflight"] is True
    assert "worker_lost" in (document.error_message or "")
    mock_delete_qdrant.assert_not_called()
    mock_cloudflare_cls.return_value.download_file_as_stream.assert_not_called()
    mock_build_service.return_value.ingest_pdf.assert_not_called()


@patch("app.tasks.ingestion_tasks.SessionLocal")
@patch("app.tasks.ingestion_tasks._cleanup_partial_writes")
@patch("app.tasks.ingestion_tasks.delete_document_qdrant_payload")
@patch("app.tasks.ingestion_tasks._build_ingestion_service")
@patch("app.services.cloudflare_service.CloudflareR2Service")
def test_parse_batch_failure_triggers_cleanup_and_failed_status(
    mock_cloudflare_cls,
    mock_build_service,
    mock_delete_qdrant,
    mock_cleanup,
    mock_session_local,
    document_and_job,
):
    """§6.3 — task layer: parse failure runs cleanup and marks document/job failed."""
    document, job = document_and_job
    fake_db = FakeSession(document, job)
    mock_session_local.return_value = fake_db

    mock_cloudflare = MagicMock()
    mock_cloudflare.resolve_storage_key.return_value = "uploads/test.pdf"
    mock_cloudflare.download_file_as_stream.return_value = BytesIO(b"%PDF-1.4")
    mock_cloudflare_cls.return_value = mock_cloudflare

    mock_service = MagicMock()
    mock_service.ingest_pdf.side_effect = ValueError("ingestion_extraction_failed")
    mock_build_service.return_value = mock_service

    with patch(
        "app.tasks.ingestion_tasks.get_worker_lost_count",
        return_value=0,
    ), patch(
        "app.tasks.ingestion_tasks.delete_worker_lost_counter",
    ):
        with pytest.raises(ValueError, match="ingestion_extraction_failed"):
            _run_task(document_id=str(document.id), redelivered=False)

    mock_cleanup.assert_called_once_with(str(document.id))
    assert mock_delete_qdrant.call_count >= 1
    assert document.status == "failed"
    assert job.status == "failed"
    assert "ingestion_extraction_failed" in (document.error_message or "")


@patch("app.tasks.ingestion_tasks.SessionLocal")
@patch("app.tasks.ingestion_tasks.delete_document_qdrant_payload")
@patch("app.tasks.ingestion_tasks._build_ingestion_service")
@patch("app.services.cloudflare_service.CloudflareR2Service")
def test_ready_document_skips_delete_at_start(
    mock_cloudflare_cls,
    mock_build_service,
    mock_delete_qdrant,
    mock_session_local,
    document_and_job,
):
    """§6.3c — when documents.status=ready, task start does not delete Qdrant points."""
    document, job = document_and_job
    document.status = "ready"
    fake_db = FakeSession(document, job)
    mock_session_local.return_value = fake_db

    mock_cloudflare = MagicMock()
    mock_cloudflare.resolve_storage_key.return_value = "uploads/test.pdf"
    mock_cloudflare.download_file_as_stream.return_value = BytesIO(b"%PDF-1.4")
    mock_cloudflare_cls.return_value = mock_cloudflare

    mock_service = MagicMock()
    mock_service.ingest_pdf.return_value = {"batch_config": {"point_count": 1}}
    mock_build_service.return_value = mock_service

    with patch(
        "app.tasks.ingestion_tasks.get_worker_lost_count",
        return_value=0,
    ), patch(
        "app.tasks.ingestion_tasks.delete_worker_lost_counter",
    ):
        result = _run_task(document_id=str(document.id), redelivered=False)

    mock_delete_qdrant.assert_not_called()
    assert document.status == "ready"
    assert result["status"] == "succeeded"
