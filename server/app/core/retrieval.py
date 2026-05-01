from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from app.core.chatbot_contract import ChatbotContractService, RetrievalContract
from app.core.version_resolution import VersionResolutionResult, VersionResolver
from app.model.user import User
from app.services.embedding_service import EmbeddingService
from app.services.qdrant_service import QdrantService


@dataclass(slots=True)
class RetrievalResult:
    contract: RetrievalContract
    version_resolution: VersionResolutionResult
    resolved_documents: list[dict[str, Any]]
    selected_version_cluster: dict[str, Any]
    selected_chunks: list[dict[str, Any]]
    clean_context: str
    resolution_reason: str


class RetrievalService:
    """Hybrid retrieval wrapper used by the chatbot runtime."""

    def __init__(self, db, qdrant_service: QdrantService, embedding_service: EmbeddingService):
        self.db = db
        self.qdrant_service = qdrant_service
        self.embedding_service = embedding_service

    def search(self, user: User, query: str, top_k: int = 5) -> RetrievalResult:
        contract = ChatbotContractService.resolve_retrieval_contract(self.db, user)

        if not contract.allowed_document_ids:
            empty_resolution = VersionResolutionResult(
                selected_version_key="",
                selected_documents=[],
                resolution_reason="no_authorized_documents",
                selected_clusters=[],
                clean_context="",
                cluster_summaries=[],
            )
            return RetrievalResult(
                contract=contract,
                version_resolution=empty_resolution,
                resolved_documents=[],
                selected_version_cluster={},
                selected_chunks=[],
                clean_context="",
                resolution_reason="no_authorized_documents",
            )

        dense_vector = self.embedding_service.embed_dense([query])[0]
        sparse_vector = list(self.embedding_service.embed_sparse([query]))[0]

        qdrant_result = self.qdrant_service.hybrid_search(
            dense_vector=dense_vector,
            sparse_indices=sparse_vector.indices.tolist(),
            sparse_values=sparse_vector.values.tolist(),
            limit=top_k,
            role_allowed=[str(role) for role in (user.role.name if getattr(user, "role", None) else ["general"])],
        )

        points = self._extract_points(qdrant_result)
        documents = [self._normalize_point(point) for point in points]
        documents = [doc for doc in documents if VersionResolver.is_temporally_valid(doc, contract.now_utc)]
        documents = VersionResolver.deduplicate_documents(documents)
        version_resolution = VersionResolver.resolve_latest_documents(documents)

        selected_documents = version_resolution.selected_documents
        selected_cluster = {"version_key": version_resolution.selected_version_key, "documents": selected_documents}

        return RetrievalResult(
            contract=contract,
            version_resolution=version_resolution,
            resolved_documents=documents,
            selected_version_cluster=selected_cluster,
            selected_chunks=selected_documents,
            clean_context=version_resolution.clean_context,
            resolution_reason=version_resolution.resolution_reason,
        )

    @staticmethod
    def _extract_points(qdrant_result: Any) -> list[dict[str, Any]]:
        points = []
        if isinstance(qdrant_result, dict):
            points = qdrant_result.get("result", {}).get("points", []) or qdrant_result.get("points", []) or []
        return [point for point in points if isinstance(point, dict)]

    @staticmethod
    def _normalize_point(point: dict[str, Any]) -> dict[str, Any]:
        payload = point.get("payload", {}) or {}
        return {
            "document_id": str(payload.get("document_id", "")),
            "chunk_id": str(point.get("id", payload.get("chunk_id", ""))),
            "content": str(payload.get("content", "")),
            "page": int(payload.get("page", 0) or 0),
            "score": float(point.get("score", 0.0) or 0.0),
            "rerank_score": float(point.get("rerank_score", 0.0) or 0.0),
            "parent_id": str(payload.get("parent_id", "")),
            "order": int(payload.get("order", 0) or 0),
            "effective_date": payload.get("effective_date"),
            "is_active": bool(payload.get("is_active", True)),
            "role_allowed": list(payload.get("role_allowed", []) or []),
        }
