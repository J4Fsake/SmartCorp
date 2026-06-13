"""
Shared helper for calling the Gemini API (generativelanguage.googleapis.com).

Provides:
- get_gemini_api_key       – validated key from settings
- gemini_auth_headers      – recommended x-goog-api-key header auth
- gemini_batch_embed_texts – dense embeddings via batchEmbedContents (with retry/backoff)
- gemini_generate_content  – single text prompt → text response
- GeminiError              – base exception for API failures
- GeminiQuotaError         – non-retryable depleted credits / billing quota
"""

from __future__ import annotations

import json
import logging
import time
from typing import Iterator, Sequence

import requests

from app.core.config import get_settings

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_GENERATE_URL = f"{GEMINI_API_BASE}/{{model}}:generateContent"
GEMINI_STREAM_GENERATE_URL = f"{GEMINI_API_BASE}/{{model}}:streamGenerateContent?alt=sse"
GEMINI_COUNT_TOKENS_URL = f"{GEMINI_API_BASE}/{{model}}:countTokens"
_PLACEHOLDER_KEY = "your_gemini_api_key_here"
_NOT_CONFIGURED_MSG = (
    "GEMINI_API_KEY is not configured. Please set a valid key in your .env file."
)


class GeminiError(RuntimeError):
    """Raised when the Gemini API returns a non-200 status or an empty response."""


class GeminiQuotaError(GeminiError):
    """
    Raised for non-retryable RESOURCE_EXHAUSTED failures such as depleted
    prepayment credits or exhausted billing quota. Retrying these is futile;
    the caller must top up credits or switch to a key with available quota.
    """


# Substrings (lowercased) in a 429 body that indicate a permanent quota/billing
# problem rather than a transient rate-limit that backoff can recover from.
_NON_RETRYABLE_429_MARKERS = (
    "credits are depleted",
    "prepayment credits",
    "billing",
)


def _is_depleted_quota_body(body: str) -> bool:
    lowered = body.lower()
    return any(marker in lowered for marker in _NON_RETRYABLE_429_MARKERS)


def _embedding_retry_settings() -> tuple[int, float, float]:
    settings = get_settings()
    max_retries = int(settings.GEMINI_EMBEDDING_MAX_RETRIES)
    base_seconds = float(settings.GEMINI_EMBEDDING_RETRY_BASE_SECONDS)
    max_seconds = float(settings.GEMINI_EMBEDDING_RETRY_MAX_SECONDS)
    return max_retries, base_seconds, max_seconds


def _retry_delay_seconds(attempt: int, base_seconds: float, max_seconds: float) -> float:
    # Exponential backoff: base * 2**attempt, capped at max_seconds.
    return min(base_seconds * (2 ** attempt), max_seconds)


def is_gemini_api_key_configured() -> bool:
    key = get_settings().GEMINI_API_KEY
    return bool(key and key.strip() and key.strip() != _PLACEHOLDER_KEY)


def get_gemini_api_key() -> str:
    key = get_settings().GEMINI_API_KEY
    if not key:
        raise GeminiError(_NOT_CONFIGURED_MSG)
    key = key.strip()
    if not key or key == _PLACEHOLDER_KEY:
        raise GeminiError(_NOT_CONFIGURED_MSG)
    return key


def gemini_auth_headers(api_key: str | None = None) -> dict[str, str]:
    key = api_key if api_key is not None else get_gemini_api_key()
    return {
        "x-goog-api-key": key,
        "Content-Type": "application/json",
    }


def _embedding_settings() -> tuple[str, str, int]:
    settings = get_settings()
    model_name = settings.GEMINI_EMBEDDING_MODEL.strip()
    model_resource = settings.gemini_embedding_model_resource
    output_dimensionality = int(settings.GEMINI_EMBEDDING_OUTPUT_DIMENSIONALITY)
    return model_name, model_resource, output_dimensionality


def gemini_batch_embed_url() -> str:
    model_name, _, _ = _embedding_settings()
    return f"{GEMINI_API_BASE}/{model_name}:batchEmbedContents"


def gemini_embed_content_url() -> str:
    model_name, _, _ = _embedding_settings()
    return f"{GEMINI_API_BASE}/{model_name}:embedContent"


def build_text_embed_request(text: str) -> dict:
    _, model_resource, output_dimensionality = _embedding_settings()
    return {
        "model": model_resource,
        "content": {"parts": [{"text": text}]},
        "output_dimensionality": output_dimensionality,
    }


def _retry_after_seconds(response: requests.Response) -> float | None:
    """Honor a server-provided Retry-After header (seconds) when present."""
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def gemini_batch_embed_texts(texts: Sequence[str], *, timeout: int = 60) -> list[list[float]]:
    """
    Embed a sequence of texts using batchEmbedContents (one vector per request item).

    Each text is sent as its own entry in the ``requests`` array, so the API
    returns one embedding per input (gemini-embedding-2 only aggregates when
    multiple parts share a single content object).

    Transient failures (429 rate-limit, 5xx, network errors) are retried with
    exponential backoff. Non-retryable RESOURCE_EXHAUSTED failures (depleted
    credits / billing) fail fast via GeminiQuotaError, since retrying cannot help.

    See https://ai.google.dev/gemini-api/docs/embeddings.
    """
    if not texts:
        return []

    payload = {"requests": [build_text_embed_request(text) for text in texts]}
    url = gemini_batch_embed_url()
    headers = gemini_auth_headers(get_gemini_api_key())
    max_retries, base_seconds, max_seconds = _embedding_retry_settings()

    last_error: GeminiError | None = None
    for attempt in range(max_retries + 1):
        try:
            response = requests.post(url, json=payload, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            last_error = GeminiError(f"Gemini batchEmbedContents request failed: {exc}")
            if attempt >= max_retries:
                raise last_error from exc
            delay = _retry_delay_seconds(attempt, base_seconds, max_seconds)
            logger.warning(
                "Gemini embedding network error (attempt %d/%d), retrying in %.1fs: %s",
                attempt + 1, max_retries + 1, delay, exc,
            )
            time.sleep(delay)
            continue

        if response.status_code == 200:
            embeddings = response.json().get("embeddings", [])
            return [emb["values"] for emb in embeddings]

        body = response.text

        # Permanent quota/billing problem: do not waste retries.
        if response.status_code == 429 and _is_depleted_quota_body(body):
            raise GeminiQuotaError(
                f"Gemini batchEmbedContents failed (quota/billing depleted, non-retryable): "
                f"status={response.status_code}, body={body}"
            )

        # Retryable: transient rate-limit (429) or server errors (5xx).
        retryable = response.status_code == 429 or 500 <= response.status_code < 600
        last_error = GeminiError(
            f"Gemini batchEmbedContents failed: status={response.status_code}, body={body}"
        )
        if not retryable or attempt >= max_retries:
            raise last_error

        delay = _retry_after_seconds(response) or _retry_delay_seconds(attempt, base_seconds, max_seconds)
        logger.warning(
            "Gemini embedding transient failure status=%d (attempt %d/%d), retrying in %.1fs",
            response.status_code, attempt + 1, max_retries + 1, delay,
        )
        time.sleep(delay)

    # Loop should always return or raise; this is a safety net.
    raise last_error or GeminiError("Gemini batchEmbedContents failed after retries")


def gemini_generate_content(
    *,
    prompt: str,
    model: str | None = None,
    temperature: float = 0.0,
    system_instruction: str | None = None,
) -> str:
    """
    Call Gemini generateContent endpoint and return the response text.

    Args:
        prompt: The user prompt text.
        model: Gemini model name. Defaults to settings.GEMINI_GENERATE_MODEL.
        temperature: Sampling temperature (0 = deterministic).
        system_instruction: Optional system instruction prepended to the conversation.

    Returns:
        The text content of the first response candidate.

    Raises:
        GeminiError: On non-200 HTTP status or empty response.
    """
    if model is None:
        model = get_settings().GEMINI_GENERATE_MODEL
    url = GEMINI_GENERATE_URL.format(model=model)
    headers = gemini_auth_headers()

    payload: dict = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": prompt}],
            }
        ],
        "generationConfig": {
            "temperature": temperature,
        },
    }

    if system_instruction:
        payload["system_instruction"] = {
            "parts": [{"text": system_instruction}]
        }

    response = requests.post(url, json=payload, headers=headers, timeout=60)
    if response.status_code != 200:
        raise GeminiError(
            f"Gemini generateContent failed: status={response.status_code}, body={response.text}"
        )

    data = response.json()
    try:
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return text.strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise GeminiError(f"Gemini returned unexpected response structure: {data}") from exc


def gemini_stream_generate_content(
    *,
    prompt: str,
    model: str | None = None,
    temperature: float = 0.0,
    system_instruction: str | None = None,
    timeout: int = 60,
) -> Iterator[str]:
    """
    Stream Gemini generateContent output token-by-token via the SSE endpoint.

    Yields incremental text deltas as they arrive. Raises GeminiError on a
    non-200 status before any tokens are produced; mid-stream transport errors
    propagate so the caller can surface a partial-failure to the client.

    See https://ai.google.dev/gemini-api/docs/text-generation#streaming.
    """
    if model is None:
        model = get_settings().GEMINI_CHAT_MODEL
    url = GEMINI_STREAM_GENERATE_URL.format(model=model)
    headers = gemini_auth_headers()

    payload: dict = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature},
    }
    if system_instruction:
        payload["system_instruction"] = {"parts": [{"text": system_instruction}]}

    with requests.post(url, json=payload, headers=headers, timeout=timeout, stream=True) as response:
        if response.status_code != 200:
            raise GeminiError(
                f"Gemini streamGenerateContent failed: status={response.status_code}, body={response.text}"
            )
        for raw_line in response.iter_lines(decode_unicode=True):
            if not raw_line or not raw_line.startswith("data:"):
                continue
            data_str = raw_line[len("data:"):].strip()
            if not data_str or data_str == "[DONE]":
                continue
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            try:
                parts = chunk["candidates"][0]["content"]["parts"]
            except (KeyError, IndexError, TypeError):
                continue
            for part in parts:
                text = part.get("text")
                if text:
                    yield text


def gemini_count_tokens(*, text: str, model: str | None = None) -> int:
    """
    Count tokens for text using Gemini's countTokens endpoint.

    Falls back to caller-level approximation when unavailable/errors.
    """
    if model is None:
        model = get_settings().GEMINI_CHAT_MODEL
    url = GEMINI_COUNT_TOKENS_URL.format(model=model)
    headers = gemini_auth_headers()
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": text}],
            }
        ]
    }
    response = requests.post(url, json=payload, headers=headers, timeout=30)
    if response.status_code != 200:
        raise GeminiError(
            f"Gemini countTokens failed: status={response.status_code}, body={response.text}"
        )

    data = response.json()
    token_count = data.get("totalTokens")
    if not isinstance(token_count, int):
        raise GeminiError(f"Gemini countTokens returned invalid response: {data}")
    return token_count
