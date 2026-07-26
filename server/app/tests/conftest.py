from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _stub_sparse_model_warm(monkeypatch, request):
    """Avoid downloading FastEmbed BM25 during API TestClient startup."""
    skip_modules = ("test_embedding_factory", "test_gemini_stream_utf8")
    if any(request.module.__name__.endswith(name) for name in skip_modules):
        yield
        return

    import app.services.embedding_factory as embedding_factory

    def _fake_warm() -> bool:
        embedding_factory._sparse_model_ready = True
        return True

    monkeypatch.setattr(embedding_factory, "warm_sparse_model", _fake_warm)
    yield
    embedding_factory._reset_sparse_model_for_tests()
