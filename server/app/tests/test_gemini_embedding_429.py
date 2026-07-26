"""Regression tests for Gemini embedding 429 classification and pacing."""

from __future__ import annotations

import json
import sys
from unittest.mock import MagicMock

import pytest

# Allow importing embedding_service without optional runtime deps in minimal test envs.
sys.modules.setdefault("fastembed", MagicMock())
_mock_openai = MagicMock()
_mock_openai.OpenAI = MagicMock
sys.modules.setdefault("openai", _mock_openai)

from app.services import gemini_client
from app.services.embedding_service import EmbeddingService
from app.services.gemini_client import GeminiQuotaError


FREE_TIER_RPM_BODY = json.dumps(
    {
        "error": {
            "code": 429,
            "message": (
                "You exceeded your current quota, please check your plan and billing details. "
                "Quota exceeded for metric: "
                "generativelanguage.googleapis.com/embed_content_free_tier_requests, "
                "limit: 100, model: gemini-embedding-2\n"
                "Please retry in 41.706538015s."
            ),
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {
                            "quotaMetric": (
                                "generativelanguage.googleapis.com/embed_content_free_tier_requests"
                            ),
                            "quotaId": "EmbedContentRequestsPerMinutePerUserPerProjectPerModel-FreeTier",
                        }
                    ],
                },
                {
                    "@type": "type.googleapis.com/google.rpc.RetryInfo",
                    "retryDelay": "41s",
                },
            ],
        }
    }
)


class FakeResponse:
    def __init__(self, status_code: int, body: str = "", headers: dict | None = None):
        self.status_code = status_code
        self.text = body
        self.headers = headers or {}

    def json(self):
        return {"embeddings": [{"values": [0.1, 0.2]}]}


def _patch_gemini_embed(monkeypatch, responses: list[FakeResponse]):
    def _fake_post(*_args, **_kwargs):
        return responses.pop(0)

    sleeps: list[float] = []
    monkeypatch.setattr(gemini_client.requests, "post", _fake_post)
    monkeypatch.setattr(gemini_client.time, "sleep", lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(gemini_client, "get_gemini_api_key", lambda: "test-key")
    monkeypatch.setattr(
        gemini_client,
        "_embedding_settings",
        lambda: ("gemini-embedding-2", "models/gemini-embedding-2", 768),
    )
    return sleeps


def test_free_tier_rpm_429_retries_with_body_retry_delay(monkeypatch):
    sleeps = _patch_gemini_embed(
        monkeypatch,
        [
            FakeResponse(429, body=FREE_TIER_RPM_BODY),
            FakeResponse(200),
        ],
    )

    vectors = gemini_client.gemini_batch_embed_texts(["hello"])
    assert vectors == [[0.1, 0.2]]
    assert sleeps == [41.0]


def test_depleted_credits_429_raises_quota_error_without_retry(monkeypatch):
    sleeps = _patch_gemini_embed(
        monkeypatch,
        [
            FakeResponse(
                429,
                body='{"error":{"message":"Your credits are depleted for this project"}}',
            ),
        ],
    )

    with pytest.raises(GeminiQuotaError, match="depleted"):
        gemini_client.gemini_batch_embed_texts(["hello"])
    assert sleeps == []


def test_billing_details_with_free_tier_is_not_depleted(monkeypatch):
    assert not gemini_client._is_depleted_quota_body(FREE_TIER_RPM_BODY)
    assert gemini_client._is_transient_rate_limit_body(FREE_TIER_RPM_BODY)


def test_retry_delay_parsed_from_message_when_no_retryinfo(monkeypatch):
    body = '{"error":{"message":"Please retry in 12.5s."}}'
    assert gemini_client._retry_delay_from_body(body) == 12.5


def test_embed_dense_paces_between_batches(monkeypatch):
    calls: list[list[str]] = []
    sleeps: list[float] = []

    def _fake_batch(batch):
        calls.append(list(batch))
        return [[0.1] for _ in batch]

    monkeypatch.setattr(
        "app.services.embedding_service.gemini_batch_embed_texts",
        _fake_batch,
    )
    monkeypatch.setattr(
        "app.services.embedding_service.get_settings",
        lambda: type(
            "S",
            (),
            {"GEMINI_EMBEDDING_MIN_INTERVAL_SECONDS": 0.7},
        )(),
    )
    monkeypatch.setattr(
        "app.services.embedding_service.get_gemini_api_key",
        lambda: "test-key",
    )
    monkeypatch.setattr(
        "app.services.embedding_service.time.sleep",
        lambda seconds: sleeps.append(seconds),
    )

    svc = EmbeddingService(client=None, _sparse_model=None)
    vectors = svc.embed_dense(["a", "b", "c"], batch_size=1)

    assert len(calls) == 3
    assert len(vectors) == 3
    assert sleeps == [0.7, 0.7]
