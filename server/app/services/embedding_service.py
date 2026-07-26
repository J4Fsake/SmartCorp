import time
from types import SimpleNamespace
from typing import Iterator, Optional, Sequence

from fastembed import SparseTextEmbedding
from openai import OpenAI

from app.core.config import get_settings
from app.services.gemini_client import GeminiError, gemini_batch_embed_texts, get_gemini_api_key


class EmbeddingService:
    def __init__(self, client: OpenAI, _sparse_model: Optional[SparseTextEmbedding]):
        self.client = client
        self.sparse_model = _sparse_model

    def _embed_batch_interval(self) -> float:
        return max(0.0, float(get_settings().GEMINI_EMBEDDING_MIN_INTERVAL_SECONDS))

    def _batch_embed_dense(self, batch: Sequence[str]) -> list[list[float]]:
        return gemini_batch_embed_texts(batch)

    def embed_dense(self, texts: Sequence[str], batch_size: int = 50):
        if not texts:
            return []
        try:
            get_gemini_api_key()
        except GeminiError as exc:
            raise RuntimeError(str(exc)) from exc

        all_embeddings: list[list[float]] = []
        interval = self._embed_batch_interval()
        for i in range(0, len(texts), batch_size):
            if i > 0 and interval > 0:
                time.sleep(interval)
            batch = list(texts[i : i + batch_size])
            all_embeddings.extend(self._batch_embed_dense(batch))

        if len(all_embeddings) != len(texts):
            raise RuntimeError(
                f"Embedding size mismatch: expected {len(texts)} vectors, got {len(all_embeddings)}"
            )
        return all_embeddings

    def embed_dense_batches(self, texts: Sequence[str], batch_size: int = 50) -> Iterator[list[list[float]]]:
        if batch_size <= 0:
            batch_size = 50
        try:
            get_gemini_api_key()
        except GeminiError as exc:
            raise RuntimeError(str(exc)) from exc

        interval = self._embed_batch_interval()
        for i in range(0, len(texts), batch_size):
            if i > 0 and interval > 0:
                time.sleep(interval)
            batch = list(texts[i : i + batch_size])
            yield self._batch_embed_dense(batch)

    def embed_sparse(self, texts: Sequence[str], batch_size: int = 128):
        if self.sparse_model is None:
            return [SimpleNamespace(indices=[], values=[]) for _ in texts]

        all_embeddings = []
        for i in range(0, len(texts), batch_size):
            batch = list(texts[i:i + batch_size])
            all_embeddings.extend(list(self.sparse_model.embed(batch)))
        return all_embeddings

    def embed_sparse_batches(self, texts: Sequence[str], batch_size: int = 128):
        if self.sparse_model is None:
            for i in range(0, len(texts), batch_size):
                yield [SimpleNamespace(indices=[], values=[]) for _ in texts[i:i + batch_size]]
            return

        for i in range(0, len(texts), batch_size):
            batch = list(texts[i:i + batch_size])
            yield list(self.sparse_model.embed(batch))
