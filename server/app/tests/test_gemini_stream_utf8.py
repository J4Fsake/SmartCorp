"""Regression tests for Gemini stream SSE UTF-8 decoding."""

from __future__ import annotations

import json
from types import SimpleNamespace

from app.services import gemini_client


class _FakeStreamResponse:
    def __init__(self, *, status_code: int = 200, lines: list[bytes] | None = None, body: str = ""):
        self.status_code = status_code
        self.text = body
        self.encoding = None
        self._lines = lines or []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def iter_lines(self):
        yield from self._lines


def _sse_line(text: str) -> bytes:
    payload = json.dumps(
        {"candidates": [{"content": {"parts": [{"text": text}]}}]},
        ensure_ascii=False,
    )
    return f"data: {payload}\n".encode("utf-8")


def test_iter_gemini_sse_text_deltas_decodes_utf8_vietnamese():
    vietnamese = "thời gian thực hiện giãn cách xã hội"
    response = _FakeStreamResponse(lines=[_sse_line(vietnamese)])

    tokens = list(gemini_client._iter_gemini_sse_text_deltas(response))

    assert tokens == [vietnamese]


def test_gemini_stream_generate_content_yields_utf8_text(monkeypatch):
    vietnamese = "Hướng dẫn đóng tiền qua Agribank"
    fake_response = _FakeStreamResponse(lines=[_sse_line(vietnamese)])

    def _fake_post(*_args, **_kwargs):
        return fake_response

    monkeypatch.setattr(gemini_client.requests, "post", _fake_post)
    monkeypatch.setattr(
        gemini_client,
        "get_settings",
        lambda: SimpleNamespace(GEMINI_CHAT_MODEL="gemini-test"),
    )

    tokens = list(gemini_client.gemini_stream_generate_content(prompt="test"))

    assert tokens == [vietnamese]
