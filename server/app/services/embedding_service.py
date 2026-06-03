from types import SimpleNamespace
from typing import List, Optional, Sequence
import requests
from openai import OpenAI
from fastembed import SparseTextEmbedding
from app.core.config import get_settings


class EmbeddingService:
    def __init__(self, client: OpenAI, _sparse_model: Optional[SparseTextEmbedding]):
        self.client = client
        self.sparse_model = _sparse_model

    def embed_dense(self, texts: Sequence[str], batch_size: int = 50):
        all_embeddings = []
        settings = get_settings()
        gemini_api_key = settings.GEMINI_API_KEY
        if not gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured in settings")

        for i in range(0, len(texts), batch_size):
            batch = list(texts[i:i + batch_size])
            url = f"https://generativelanguage.googleapis.com/v1beta/models/text-embedding-004:batchEmbedContents?key={gemini_api_key}"
            payload = {
                "requests": [
                    {
                        "model": "models/text-embedding-004",
                        "content": {
                            "parts": [{"text": text}]
                        }
                    }
                    for text in batch
                ]
            }

            response = requests.post(url, json=payload)
            if response.status_code != 200:
                raise RuntimeError(
                    f"Gemini API Embedding call failed: status_code={response.status_code}, response={response.text}"
                )

            res_data = response.json()
            batch_embeddings = [emb["values"] for emb in res_data.get("embeddings", [])]
            all_embeddings.extend(batch_embeddings)

        if len(all_embeddings) != len(texts):
            raise RuntimeError(
                f"Embedding size mismatch: expected {len(texts)} vectors, got {len(all_embeddings)}"
            )

        return all_embeddings

    def embed_dense_batches(self, texts: Sequence[str], batch_size: int = 50):
        if batch_size <= 0:
            batch_size = 50

        settings = get_settings()
        gemini_api_key = settings.GEMINI_API_KEY
        if not gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured in settings")

        for i in range(0, len(texts), batch_size):
            batch = list(texts[i:i + batch_size])
            url = f"https://generativelanguage.googleapis.com/v1beta/models/text-embedding-004:batchEmbedContents?key={gemini_api_key}"
            payload = {
                "requests": [
                    {
                        "model": "models/text-embedding-004",
                        "content": {
                            "parts": [{"text": text}]
                        }
                    }
                    for text in batch
                ]
            }

            response = requests.post(url, json=payload)
            if response.status_code != 200:
                raise RuntimeError(
                    f"Gemini API Embedding call failed: status_code={response.status_code}, response={response.text}"
                )

            res_data = response.json()
            yield [emb["values"] for emb in res_data.get("embeddings", [])]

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