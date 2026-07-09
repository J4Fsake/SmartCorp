from unittest.mock import MagicMock, patch

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.services.ingestion_worker_lost_counter import (
    WORKER_LOST_COUNTER_TTL_SECONDS,
    WORKER_LOST_KEY_PREFIX,
    WorkerLostCounterUnavailable,
    delete_worker_lost_counter,
    get_worker_lost_count,
    increment_worker_lost_redelivery,
    worker_lost_counter_key,
    _redis_client,
)


@pytest.fixture(autouse=True)
def _clear_redis_client_cache():
    _redis_client.cache_clear()
    yield
    _redis_client.cache_clear()


def test_worker_lost_counter_key_format():
    assert worker_lost_counter_key("doc-123") == f"{WORKER_LOST_KEY_PREFIX}:doc-123"


def test_worker_lost_counter_key_rejects_blank_document_id():
    with pytest.raises(ValueError, match="document_id_required"):
        worker_lost_counter_key("  ")


def test_increment_worker_lost_redelivery_increments_and_sets_ttl():
    mock_client = MagicMock()
    mock_pipe = MagicMock()
    mock_pipe.execute.return_value = [2, True]
    mock_client.pipeline.return_value.__enter__.return_value = mock_pipe

    with patch(
        "app.services.ingestion_worker_lost_counter._redis_client",
        return_value=mock_client,
    ):
        count = increment_worker_lost_redelivery("doc-abc")

    assert count == 2
    mock_pipe.incr.assert_called_once_with(f"{WORKER_LOST_KEY_PREFIX}:doc-abc")
    mock_pipe.expire.assert_called_once_with(
        f"{WORKER_LOST_KEY_PREFIX}:doc-abc",
        WORKER_LOST_COUNTER_TTL_SECONDS,
    )


def test_delete_worker_lost_counter_deletes_key():
    mock_client = MagicMock()

    with patch(
        "app.services.ingestion_worker_lost_counter._redis_client",
        return_value=mock_client,
    ):
        delete_worker_lost_counter("doc-abc")

    mock_client.delete.assert_called_once_with(f"{WORKER_LOST_KEY_PREFIX}:doc-abc")


def test_get_worker_lost_count_returns_zero_when_missing():
    mock_client = MagicMock()
    mock_client.get.return_value = None

    with patch(
        "app.services.ingestion_worker_lost_counter._redis_client",
        return_value=mock_client,
    ):
        assert get_worker_lost_count("doc-abc") == 0


def test_redis_errors_fail_closed():
    mock_client = MagicMock()
    mock_pipe = MagicMock()
    mock_pipe.execute.side_effect = RedisConnectionError("down")
    mock_client.pipeline.return_value.__enter__.return_value = mock_pipe

    with patch(
        "app.services.ingestion_worker_lost_counter._redis_client",
        return_value=mock_client,
    ):
        with pytest.raises(WorkerLostCounterUnavailable):
            increment_worker_lost_redelivery("doc-abc")
