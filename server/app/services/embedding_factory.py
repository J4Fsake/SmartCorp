from __future__ import annotations

import logging
from typing import Optional

from fastembed import SparseTextEmbedding

from app.core.config import get_settings
from app.services.embedding_service import EmbeddingService

logger = logging.getLogger(__name__)

_sparse_model_instance: Optional[SparseTextEmbedding] = None
_sparse_model_ready: bool = False


def is_sparse_model_ready() -> bool:
    return _sparse_model_ready


def get_sparse_model() -> SparseTextEmbedding:
    global _sparse_model_instance, _sparse_model_ready
    if _sparse_model_instance is None:
        settings = get_settings()
        _sparse_model_instance = SparseTextEmbedding(model_name=settings.SPARSE_EMBEDDING_MODEL)
        _sparse_model_ready = True
    return _sparse_model_instance


def warm_sparse_model() -> bool:
    """Eager-load sparse model at process start (API or Celery worker)."""
    global _sparse_model_ready
    try:
        get_sparse_model()
        return True
    except Exception:
        logger.exception("sparse_model_warm_failed")
        _sparse_model_ready = False
        return False


def build_embedding_service() -> EmbeddingService:
    return EmbeddingService(client=None, _sparse_model=get_sparse_model())


def _reset_sparse_model_for_tests() -> None:
    global _sparse_model_instance, _sparse_model_ready
    _sparse_model_instance = None
    _sparse_model_ready = False
