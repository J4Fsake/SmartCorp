"""Redis-backed worker-lost redelivery counter for ingestion tasks.

Key semantics (wired in ingestion_tasks §4): INCR only on Celery redelivery;
TTL prevents stale keys; callers fail closed when Redis is unavailable.
"""

from __future__ import annotations

from functools import lru_cache

import redis
from redis.exceptions import RedisError

from app.core.config import get_settings

WORKER_LOST_KEY_PREFIX = "smartcope:ingestion:worker_lost"
WORKER_LOST_COUNTER_TTL_SECONDS = 24 * 3600


class WorkerLostCounterUnavailable(RuntimeError):
    """Redis could not be reached; ingestion must fail closed (no heavy work)."""


def worker_lost_counter_key(document_id: str) -> str:
    doc_id = str(document_id or "").strip()
    if not doc_id:
        raise ValueError("document_id_required")
    return f"{WORKER_LOST_KEY_PREFIX}:{doc_id}"


@lru_cache
def _redis_client() -> redis.Redis:
    settings = get_settings()
    return redis.Redis.from_url(
        settings.CELERY_BROKER_URL,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=5,
    )


def increment_worker_lost_redelivery(document_id: str) -> int:
    """Increment the worker-lost counter and refresh its TTL."""
    client = _redis_client()
    key = worker_lost_counter_key(document_id)
    try:
        with client.pipeline() as pipe:
            pipe.incr(key)
            pipe.expire(key, WORKER_LOST_COUNTER_TTL_SECONDS)
            count, _ = pipe.execute()
        return int(count)
    except RedisError as exc:
        raise WorkerLostCounterUnavailable("worker_lost_counter_redis_unavailable") from exc


def delete_worker_lost_counter(document_id: str) -> None:
    """Remove the counter after terminal success or catchable failure."""
    client = _redis_client()
    key = worker_lost_counter_key(document_id)
    try:
        client.delete(key)
    except RedisError as exc:
        raise WorkerLostCounterUnavailable("worker_lost_counter_redis_unavailable") from exc


def get_worker_lost_count(document_id: str) -> int:
    """Return current counter value (0 when key is absent)."""
    client = _redis_client()
    key = worker_lost_counter_key(document_id)
    try:
        raw = client.get(key)
        return int(raw) if raw is not None else 0
    except RedisError as exc:
        raise WorkerLostCounterUnavailable("worker_lost_counter_redis_unavailable") from exc
