"""Broker integration for worker-lost redelivery (tasks.md §6.1b).

Requires a live Redis broker (CELERY_BROKER_URL). Skips when Redis is unreachable.
"""

from __future__ import annotations

import os
import uuid

import pytest
import redis
from celery import Celery
from celery.contrib.testing.worker import start_worker
from celery.exceptions import Reject

from app.core.config import get_settings
from app.services.ingestion_worker_lost_counter import (
    delete_worker_lost_counter,
    get_worker_lost_count,
    _redis_client,
)


def _broker_url() -> str:
    return os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/15")


def _redis_available(url: str) -> bool:
    try:
        client = redis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)
        client.ping()
        return True
    except (redis.RedisError, OSError):
        return False


@pytest.fixture
def broker_url(monkeypatch):
    url = _broker_url()
    if not _redis_available(url):
        pytest.skip(f"Redis broker unavailable at {url}")
    monkeypatch.setenv("CELERY_BROKER_URL", url)
    get_settings.cache_clear()
    _redis_client.cache_clear()
    return url


@pytest.fixture
def broker_celery_app(broker_url):
    app = Celery(
        "ingestion_redelivery_probe",
        broker=broker_url,
        backend=broker_url,
    )
    app.conf.update(
        task_always_eager=False,
        task_eager_propagates=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
    )

    @app.task(bind=True, name="redelivery_probe", acks_late=True)
    def redelivery_probe(self, document_id: str) -> dict:
        from app.services.ingestion_worker_lost_counter import increment_worker_lost_redelivery

        is_redelivered = bool(self.request.delivery_info.get("redelivered"))
        if not is_redelivered:
            raise Reject(requeue=True)
        count = increment_worker_lost_redelivery(document_id)
        return {"redelivered": is_redelivered, "count": count}

    yield app
    app.control.purge()


@pytest.fixture(autouse=True)
def _clear_redis_client_cache():
    _redis_client.cache_clear()
    yield
    _redis_client.cache_clear()


def test_redelivered_flag_and_counter_increment_on_real_broker(broker_celery_app):
    """§6.1b — Celery redelivery on real Redis sets redelivered=true and increments counter."""
    doc_id = f"broker-probe-{uuid.uuid4()}"
    delete_worker_lost_counter(doc_id)

    with start_worker(broker_celery_app, perform_ping_check=False, concurrency=1):
        async_result = broker_celery_app.send_task(
            "redelivery_probe",
            args=[doc_id],
            queue="celery",
        )
        result = async_result.get(timeout=30)

    assert result["redelivered"] is True
    assert result["count"] == 1
    assert get_worker_lost_count(doc_id) == 1

    delete_worker_lost_counter(doc_id)


def test_task_is_redelivered_reads_broker_delivery_info(broker_celery_app):
    """§6.1b — ingestion task helper observes broker-provided delivery_info on redelivery."""
    from app.tasks.ingestion_tasks import _task_is_redelivered

    observed: list[bool] = []

    @broker_celery_app.task(bind=True, name="ingestion_redelivery_observer", acks_late=True)
    def ingestion_redelivery_observer(self):
        observed.append(_task_is_redelivered(self))
        if not observed[-1]:
            raise Reject(requeue=True)
        return observed[-1]

    with start_worker(broker_celery_app, perform_ping_check=False, concurrency=1):
        async_result = broker_celery_app.send_task(
            "ingestion_redelivery_observer",
            queue="celery",
        )
        assert async_result.get(timeout=30) is True

    assert observed == [False, True]
