from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.services.reingest_metrics import (
    compute_reingest_completion_pct,
    count_reingest_pending_documents,
    get_reingest_metrics,
    log_reingest_pending_count,
    parse_normalization_deployed_at,
)


class ScalarQuery:
    def __init__(self, value):
        self._value = value

    def filter(self, *args, **kwargs):
        return self

    def outerjoin(self, *args, **kwargs):
        return self

    def scalar(self):
        return self._value


def test_parse_normalization_deployed_at_accepts_zulu_iso():
    parsed = parse_normalization_deployed_at("2026-07-12T10:00:00Z")
    assert parsed == datetime(2026, 7, 12, 10, 0, tzinfo=timezone.utc)


def test_compute_reingest_completion_pct_handles_partial_completion():
    assert compute_reingest_completion_pct(pending=2, total=6) == pytest.approx(66.7)


def test_count_reingest_pending_documents_without_deploy_timestamp_uses_ready_total():
    db = MagicMock()
    db.query.return_value = ScalarQuery(7)

    with patch("app.services.reingest_metrics.get_settings") as mock_settings:
        mock_settings.return_value.NORMALIZATION_DEPLOYED_AT = None
        assert count_reingest_pending_documents(db) == 7


def test_count_reingest_pending_documents_with_deploy_timestamp_queries_post_deploy_gap():
    db = MagicMock()
    with patch("app.services.reingest_metrics.get_settings") as mock_settings, patch(
        "app.services.reingest_metrics._count_pending_since_normalization_deploy",
        return_value=2,
    ) as mock_pending_since_deploy:
        mock_settings.return_value.NORMALIZATION_DEPLOYED_AT = "2026-07-12T10:00:00Z"
        assert count_reingest_pending_documents(db) == 2
        mock_pending_since_deploy.assert_called_once()


def test_get_reingest_metrics_returns_completion_fields():
    db = MagicMock()
    with patch("app.services.reingest_metrics.count_reingest_pending_documents", return_value=2), patch(
        "app.services.reingest_metrics.count_reingest_total_ready_documents",
        return_value=6,
    ):
        metrics = get_reingest_metrics(db)

    assert metrics == {
        "reingest_pending_count": 2,
        "reingest_total_ready_count": 6,
        "reingest_completion_pct": pytest.approx(66.7),
    }


def test_log_reingest_pending_count_emits_structured_log(caplog):
    db = MagicMock()
    with patch(
        "app.services.reingest_metrics.get_reingest_metrics",
        return_value={
            "reingest_pending_count": 1,
            "reingest_total_ready_count": 4,
            "reingest_completion_pct": 75.0,
        },
    ):
        with caplog.at_level("INFO"):
            metrics = log_reingest_pending_count(db)

    assert metrics["reingest_pending_count"] == 1
    assert metrics["reingest_completion_pct"] == 75.0
    assert any("reingest_pending_count" in record.message for record in caplog.records)
