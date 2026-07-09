"""Watchdog tests for stale processing reconciliation (tasks.md §6.5, §6.6)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from app.model.document import Document
from app.model.ingestion_job import IngestionJob
from app.tasks.ingestion_tasks import (
    JOB_STATUS_FAILED,
    JOB_STATUS_RUNNING,
    _stale_processing_error_text,
    reconcile_stale_ingestion_jobs,
)


class _StaleFakeQuery:
    def __init__(self, rows: list[tuple[Document, IngestionJob]]):
        self._rows = rows

    def join(self, *_args, **_kwargs):
        return self

    def filter(self, *_args, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def all(self):
        return self._rows


class StaleFakeSession:
    def __init__(self, rows: list[tuple[Document, IngestionJob]]):
        self.rows = rows
        self.committed = False

    def query(self, *_args, **_kwargs):
        return _StaleFakeQuery(self.rows)

    def add(self, _obj):
        return None

    def add_all(self, _objs):
        return None

    def commit(self):
        self.committed = True

    def close(self):
        return None


@pytest.fixture
def stale_document_and_job():
    doc_id = uuid.uuid4()
    job_id = uuid.uuid4()
    document = Document(
        id=doc_id,
        user_id=uuid.uuid4(),
        filename="stale.pdf",
        file_url="r2://bucket/stale.pdf",
        status="processing",
    )
    job = IngestionJob(
        id=job_id,
        document_id=doc_id,
        correlation_id=str(doc_id),
        status=JOB_STATUS_RUNNING,
        current_stage="embed",
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow() - timedelta(hours=2),
    )
    return document, job


def test_watchdog_positive_fails_stale_job(stale_document_and_job):
    document, job = stale_document_and_job
    fake_db = StaleFakeSession([(document, job)])
    timeout_seconds = 1800
    error_text = _stale_processing_error_text(timeout_seconds)

    with patch("app.tasks.ingestion_tasks.SessionLocal", return_value=fake_db), patch(
        "app.tasks.ingestion_tasks._find_stale_processing_jobs",
        return_value=[(document, job)],
    ), patch(
        "app.tasks.ingestion_tasks._cleanup_partial_writes",
    ) as mock_cleanup, patch(
        "app.tasks.ingestion_tasks._best_effort_delete_worker_lost_counter",
    ), patch(
        "app.tasks.ingestion_tasks.settings.INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS",
        timeout_seconds,
    ):
        result = reconcile_stale_ingestion_jobs.run()

    assert result["reconciled_count"] == 1
    assert result["document_ids"] == [str(document.id)]
    assert result["timeout_seconds"] == timeout_seconds
    assert document.status == "failed"
    assert job.status == JOB_STATUS_FAILED
    assert job.last_error == error_text
    assert "stale_processing_timeout" in (job.last_error or "")
    assert job.finished_at is not None
    assert fake_db.committed
    mock_cleanup.assert_called_once_with(str(document.id))


def test_watchdog_negative_skips_fresh_heartbeat(stale_document_and_job):
    document, job = stale_document_and_job
    job.updated_at = datetime.utcnow()
    fake_db = StaleFakeSession([])

    with patch("app.tasks.ingestion_tasks.SessionLocal", return_value=fake_db), patch(
        "app.tasks.ingestion_tasks._find_stale_processing_jobs",
        return_value=[],
    ), patch(
        "app.tasks.ingestion_tasks._fail_stale_ingestion_job",
    ) as mock_fail:
        result = reconcile_stale_ingestion_jobs.run()

    assert result["reconciled_count"] == 0
    assert result["document_ids"] == []
    assert document.status == "processing"
    assert job.status == JOB_STATUS_RUNNING
    mock_fail.assert_not_called()
