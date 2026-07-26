from __future__ import annotations

import pytest

from app.services.embedding_factory import (
    _reset_sparse_model_for_tests,
    build_embedding_service,
    get_sparse_model,
    is_sparse_model_ready,
    warm_sparse_model,
)


class FakeSparseModel:
    def embed(self, texts):
        for _text in texts:
            yield type("Sparse", (), {"indices": [0, 1, 2], "values": [0.5, 0.3, 0.2]})()


def test_build_embedding_service_produces_non_empty_sparse_vectors(monkeypatch):
    monkeypatch.setattr("app.services.embedding_factory.get_sparse_model", lambda: FakeSparseModel())

    service = build_embedding_service()
    sparse = list(service.embed_sparse(["nghi phep"]))[0]

    assert len(sparse.indices) > 0
    assert len(sparse.values) > 0
    assert len(sparse.indices) == len(sparse.values)


def test_get_sparse_model_is_singleton(monkeypatch):
    _reset_sparse_model_for_tests()
    created: list[FakeSparseModel] = []

    def _factory(*, model_name: str):
        del model_name
        model = FakeSparseModel()
        created.append(model)
        return model

    monkeypatch.setattr("app.services.embedding_factory.SparseTextEmbedding", _factory)

    first = get_sparse_model()
    second = get_sparse_model()

    assert first is second
    assert len(created) == 1
    _reset_sparse_model_for_tests()


def test_build_embedding_service_uses_configured_sparse_model_name(monkeypatch):
    _reset_sparse_model_for_tests()
    captured: list[str] = []

    def _factory(*, model_name: str):
        captured.append(model_name)
        return FakeSparseModel()

    monkeypatch.setattr("app.services.embedding_factory.SparseTextEmbedding", _factory)
    monkeypatch.setattr(
        "app.services.embedding_factory.get_settings",
        lambda: type("Settings", (), {"SPARSE_EMBEDDING_MODEL": "Qdrant/bm25-custom"})(),
    )

    build_embedding_service()

    assert captured == ["Qdrant/bm25-custom"]
    _reset_sparse_model_for_tests()


def test_warm_sparse_model_success(monkeypatch):
    _reset_sparse_model_for_tests()
    monkeypatch.setattr("app.services.embedding_factory.get_sparse_model", lambda: FakeSparseModel())

    assert warm_sparse_model() is True
    assert is_sparse_model_ready() is True


def test_warm_sparse_model_failure(monkeypatch):
    _reset_sparse_model_for_tests()

    def _boom():
        raise RuntimeError("load failed")

    monkeypatch.setattr("app.services.embedding_factory.get_sparse_model", _boom)

    assert warm_sparse_model() is False
    assert is_sparse_model_ready() is False
    _reset_sparse_model_for_tests()
