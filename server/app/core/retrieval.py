from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import and_, or_

from app.core.chatbot_contract import ChatbotContractService, RetrievalContract
from app.core.config import get_settings
from app.helpers.text_normalize import normalize_for_dense, normalize_for_sparse
from app.model.document import Document
from app.model.document_permission import DocumentPermission
from app.core.version_resolution import VersionResolutionResult, VersionResolver
from app.model.user import User
from app.services.embedding_service import EmbeddingService
from app.services.qdrant_service import QdrantService
from app.services.reranker import RerankCandidate, create_reranker

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class RetrievalResult:
    contract: RetrievalContract
    version_resolution: VersionResolutionResult
    resolved_documents: list[dict[str, Any]]
    selected_version_cluster: dict[str, Any]
    selected_chunks: list[dict[str, Any]]
    clean_context: str
    resolution_reason: str


class RetrievalDependencyError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class RetrievalService:
    """Hybrid retrieval wrapper used by the chatbot runtime."""

    def __init__(
        self,
        db,
        qdrant_service: QdrantService,
        embedding_service: EmbeddingService,
        reranker=None,
    ):
        self.db = db
        self.qdrant_service = qdrant_service
        self.embedding_service = embedding_service
        self.settings = get_settings()
        self.reranker = reranker or create_reranker(self.settings)

    def search(self, user: User, query: str, top_k: int = 5) -> RetrievalResult:
        start = time.perf_counter()
        contract = ChatbotContractService.resolve_retrieval_contract(self.db, user)

        if not contract.allowed_document_ids:
            latency_ms = int((time.perf_counter() - start) * 1000)
            self._log_retrieval_audit(
                user=user,
                query=query,
                selected_chunks=[],
                pg_deny_count=0,
                status="no_authorized_documents",
                latency_ms=latency_ms,
            )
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

        top_k = max(1, int(top_k))

        if not query.strip():
            latency_ms = int((time.perf_counter() - start) * 1000)
            self._log_retrieval_audit(
                user=user,
                query=query,
                selected_chunks=[],
                pg_deny_count=0,
                status="no_authorized_matches",
                latency_ms=latency_ms,
            )
            empty_resolution = VersionResolutionResult(
                selected_version_key="",
                selected_documents=[],
                resolution_reason="empty_query",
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
                resolution_reason="empty_query",
            )

        dense_input = normalize_for_dense(query)
        sparse_input = normalize_for_sparse(query)

        try:
            dense_vector = self.embedding_service.embed_dense([dense_input])[0]
            sparse_vector = list(self.embedding_service.embed_sparse([sparse_input]))[0]
        except Exception as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            self._log_retrieval_audit(
                user=user,
                query=query,
                selected_chunks=[],
                pg_deny_count=0,
                status="embedding_error",
                latency_ms=latency_ms,
            )
            raise RetrievalDependencyError(
                code="EMBEDDING_ERROR",
                message="Failed to generate query embeddings for retrieval.",
            ) from exc
        sparse_indices = self._to_plain_list(getattr(sparse_vector, "indices", []))
        sparse_values = self._to_plain_list(getattr(sparse_vector, "values", []))
        if query.strip() and (not sparse_indices or not sparse_values):
            latency_ms = int((time.perf_counter() - start) * 1000)
            self._log_retrieval_audit(
                user=user,
                query=query,
                selected_chunks=[],
                pg_deny_count=0,
                status="embedding_error",
                latency_ms=latency_ms,
            )
            raise RetrievalDependencyError(
                code="EMBEDDING_ERROR",
                message="Failed to generate query embeddings for retrieval.",
            )

        role_allowed = self._resolve_user_roles(user)
        overfetch_multiplier = max(1, int(self.settings.OVERFETCH_MULTIPLIER or 1))
        qdrant_limit = max(top_k, top_k * overfetch_multiplier)
        allowed_document_ids = [str(doc_id) for doc_id in contract.allowed_document_ids]
        try:
            qdrant_result = self.qdrant_service.hybrid_search(
                dense_vector=dense_vector,
                sparse_indices=sparse_indices,
                sparse_values=sparse_values,
                limit=qdrant_limit,
                role_allowed=role_allowed,
                document_ids=allowed_document_ids,
            )
        except Exception as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            self._log_retrieval_audit(
                user=user,
                query=query,
                selected_chunks=[],
                pg_deny_count=0,
                status="qdrant_error",
                latency_ms=latency_ms,
            )
            raise RetrievalDependencyError(
                code="QDRANT_SEARCH_ERROR",
                message="Failed to retrieve candidates from vector index.",
            ) from exc

        points = self._extract_points(qdrant_result)
        qdrant_count = len(points)
        documents = [self._normalize_point(point) for point in points]
        documents = [doc for doc in documents if VersionResolver.is_temporally_valid(doc, contract.now_utc)]
        temporal_count = len(documents)
        documents, pg_deny_count = self._apply_pg_batch_authorization(documents=documents, contract=contract)
        pg_auth_count = len(documents)
        documents = VersionResolver.deduplicate_documents(documents)
        dedup_count = len(documents)
        documents = self._rerank_documents(query=dense_input, documents=documents)
        version_resolution = VersionResolver.resolve_latest_documents(documents)

        selected_documents = self._sort_selected_chunks(version_resolution.selected_documents)[:top_k]
        logger.debug(
            "retrieval_stage_counts",
            extra={
                "stage_counts": {
                    "qdrant": qdrant_count,
                    "temporal": temporal_count,
                    "pg_auth": pg_auth_count,
                    "pg_deny": pg_deny_count,
                    "dedup": dedup_count,
                    "selected": len(selected_documents),
                }
            },
        )
        self._enrich_chunks_with_pg_metadata(selected_documents)
        selected_chunks = self._to_raw_chunk_response(selected_documents)
        selected_cluster = {"version_key": version_resolution.selected_version_key, "documents": selected_documents}
        latency_ms = int((time.perf_counter() - start) * 1000)
        status = "success" if selected_chunks else "no_authorized_matches"
        self._log_retrieval_audit(
            user=user,
            query=query,
            selected_chunks=selected_chunks,
            pg_deny_count=pg_deny_count,
            status=status,
            latency_ms=latency_ms,
        )

        return RetrievalResult(
            contract=contract,
            version_resolution=version_resolution,
            resolved_documents=documents,
            selected_version_cluster=selected_cluster,
            selected_chunks=selected_chunks,
            clean_context=version_resolution.clean_context,
            resolution_reason=version_resolution.resolution_reason,
        )

    def _log_retrieval_audit(
        self,
        *,
        user: User,
        query: str,
        selected_chunks: list[dict[str, Any]],
        pg_deny_count: int,
        status: str,
        latency_ms: int,
    ) -> None:
        chunk_ids = [str(item.get("chunk_id", "")) for item in selected_chunks if item.get("chunk_id")]
        is_fallback = any(bool(item.get("is_fallback", False)) for item in selected_chunks)
        logger.info(
            "retrieval_audit",
            extra={
                "user_id": str(getattr(user, "id", "")),
                "query": query,
                "chunk_ids": chunk_ids,
                "pg_deny_count": int(pg_deny_count),
                "reranker_mode": str(getattr(self.settings, "RETRIEVAL_RERANKER", "none")),
                "is_fallback": is_fallback,
                "latency_ms": int(max(0, latency_ms)),
                "status": status,
            },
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
        citation = payload.get("citation", {}) or {}
        document_id = payload.get("document_id", "") or citation.get("document_id", "")
        page_number = payload.get("page", 0) or citation.get("page_number", 0)
        document_version_id = citation.get("document_version_id") or payload.get("document_version_id") or None
        return {
            "document_id": str(document_id),
            "chunk_id": str(point.get("id", payload.get("chunk_id", ""))),
            "content": str(payload.get("content", "")),
            "page": int(page_number or 0),
            "score": float(point.get("score", 0.0) or 0.0),
            "rerank_score": float(point.get("rerank_score", 0.0) or 0.0),
            "parent_id": str(payload.get("parent_id", "")),
            "order": int(payload.get("order", 0) or 0),
            "effective_date": payload.get("effective_date"),
            "is_active": bool(payload.get("is_active", True)),
            "role_allowed": list(payload.get("role_allowed", []) or []),
            "document_version_id": document_version_id,
        }

    @staticmethod
    def _to_plain_list(value: Any) -> list[Any]:
        if value is None:
            return []
        if hasattr(value, "tolist"):
            converted = value.tolist()
            return list(converted) if isinstance(converted, list) else [converted]
        if isinstance(value, list):
            return value
        if isinstance(value, tuple):
            return list(value)
        return [value]

    def _rerank_documents(self, *, query: str, documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not documents:
            return documents

        rerank_k = max(1, int(self.settings.RERANK_K or 1))
        rerank_candidates = documents[:rerank_k]
        trailing_candidates = documents[rerank_k:]

        candidates = [
            RerankCandidate(
                chunk_id=str(item.get("chunk_id", "")),
                content=str(item.get("content", "")),
                score=float(item.get("score", 0.0) or 0.0),
                metadata={"document_id": str(item.get("document_id", ""))},
            )
            for item in rerank_candidates
        ]
        if not candidates:
            return documents

        try:
            reranked = self.reranker.rerank(query, candidates)
        except Exception:
            for item in documents:
                item["is_fallback"] = True
            self._apply_rank_based_normalization(documents)
            return documents

        score_by_chunk_id = {item.chunk_id: float(item.relevance_score or 0.0) for item in reranked}
        rerankable_ids = set(score_by_chunk_id.keys())

        rerank_candidates.sort(
            key=lambda item: score_by_chunk_id.get(str(item.get("chunk_id", "")), float("-inf")),
            reverse=True,
        )
        for item in rerank_candidates:
            chunk_id = str(item.get("chunk_id", ""))
            if chunk_id in rerankable_ids:
                rerank_score = score_by_chunk_id[chunk_id]
                item["rerank_score"] = rerank_score
                item["score"] = rerank_score
            item["is_fallback"] = False
        for item in trailing_candidates:
            item["is_fallback"] = False

        reranked_documents = rerank_candidates + trailing_candidates
        self._apply_min_max_normalization(reranked_documents)
        return reranked_documents

    @staticmethod
    def _sort_selected_chunks(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return sorted(
            chunks,
            key=lambda item: (
                -float(item.get("score", 0.0) or 0.0),
                int(item.get("order", 0) or 0),
                int(item.get("page", 0) or 0),
            ),
        )

    @staticmethod
    def _apply_min_max_normalization(documents: list[dict[str, Any]]) -> None:
        if not documents:
            return

        scores = [float(item.get("score", 0.0) or 0.0) for item in documents]
        min_score = min(scores)
        max_score = max(scores)
        spread = max_score - min_score
        if spread <= 0:
            for item in documents:
                item["normalized_score"] = 1.0
            return

        for item in documents:
            score = float(item.get("score", 0.0) or 0.0)
            normalized_score = (score - min_score) / spread
            item["normalized_score"] = max(0.0, min(1.0, normalized_score))

    @staticmethod
    def _apply_rank_based_normalization(documents: list[dict[str, Any]]) -> None:
        if not documents:
            return

        denominator = max(len(documents) - 1, 1)
        for index, item in enumerate(documents):
            item["normalized_score"] = 1.0 - (index / denominator)

    @staticmethod
    def _to_raw_chunk_response(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        raw_chunks: list[dict[str, Any]] = []
        for item in chunks:
            page_number = int(item.get("page_number", item.get("page", 0)) or 0)
            raw_chunk: dict[str, Any] = {
                "chunk_id": str(item.get("chunk_id", "")),
                "document_id": str(item.get("document_id", "")),
                "content": str(item.get("content", "")),
                "page_number": page_number,
                "normalized_score": float(item.get("normalized_score", 0.0) or 0.0),
                "is_fallback": bool(item.get("is_fallback", False)),
            }
            citation = item.get("citation")
            if isinstance(citation, dict):
                raw_chunk["citation"] = citation
            evidence = item.get("evidence")
            if isinstance(evidence, dict):
                raw_chunk["evidence"] = evidence
            raw_chunks.append(raw_chunk)
        return raw_chunks

    @staticmethod
    def _resolve_user_roles(user: User) -> list[str]:
        roles: set[str] = set()
        if getattr(user, "role_ref", None) and getattr(user.role_ref, "name", None):
            roles.add(str(user.role_ref.name).strip().lower())
        role_str = getattr(user, "role", None)
        if isinstance(role_str, str) and role_str.strip():
            roles.add(role_str.strip().lower())
        if not roles:
            roles.add("general")
        return sorted(roles)

    def _apply_pg_batch_authorization(
        self,
        *,
        documents: list[dict[str, Any]],
        contract: RetrievalContract,
    ) -> tuple[list[dict[str, Any]], int]:
        if not documents or not contract.allowed_document_ids:
            return [], len(documents)

        candidate_doc_ids: set[UUID] = set()
        for item in documents:
            try:
                candidate_doc_ids.add(UUID(str(item.get("document_id", ""))))
            except Exception:
                continue
        if not candidate_doc_ids:
            return [], len(documents)

        base_clause = and_(
            Document.id.in_(list(candidate_doc_ids)),
            Document.id.in_(list(contract.allowed_document_ids)),
            Document.deleted_at.is_(None),
            Document.status == "ready",
            or_(Document.effective_date.is_(None), Document.effective_date <= contract.now_utc),
        )
        base_rows = self.db.query(Document.id).filter(base_clause).all()
        authorized_doc_ids: set[UUID] = {row[0] for row in base_rows}

        if contract.role_id is not None:
            role_rows = (
                self.db.query(Document.id)
                .join(DocumentPermission, DocumentPermission.document_id == Document.id)
                .filter(base_clause, DocumentPermission.role_id == contract.role_id)
                .all()
            )
            authorized_doc_ids.update(row[0] for row in role_rows)

        authorized_documents: list[dict[str, Any]] = []
        for item in documents:
            try:
                doc_id = UUID(str(item.get("document_id", "")))
            except Exception:
                continue
            if doc_id in authorized_doc_ids:
                authorized_documents.append(item)

        pg_deny_count = max(0, len(documents) - len(authorized_documents))
        logger.info(
            "retrieval_pg_recheck",
            extra={
                "candidate_count": len(documents),
                "authorized_count": len(authorized_documents),
                "pg_deny_count": pg_deny_count,
            },
        )
        return authorized_documents, pg_deny_count

    def _enrich_chunks_with_pg_metadata(self, chunks: list[dict[str, Any]]) -> None:
        if not chunks:
            return

        document_ids: set[str] = set()
        chunk_ids: set[str] = set()
        for item in chunks:
            document_id = str(item.get("document_id", "")).strip()
            chunk_id = str(item.get("chunk_id", "")).strip()
            if document_id:
                document_ids.add(document_id)
            if chunk_id:
                chunk_ids.add(chunk_id)

        if not document_ids or not chunk_ids:
            return

        citation_rows: list[dict[str, Any]] = []
        evidence_rows: list[dict[str, Any]] = []

        try:
            if hasattr(self.qdrant_service, "get_document_citations_batch"):
                citation_rows = list(
                    self.qdrant_service.get_document_citations_batch(
                        document_ids=sorted(document_ids),
                        chunk_ids=sorted(chunk_ids),
                    )
                    or []
                )
            elif hasattr(self.qdrant_service, "get_document_citations"):
                for document_id in sorted(document_ids):
                    citation_rows.extend(self.qdrant_service.get_document_citations(document_id) or [])

            if hasattr(self.qdrant_service, "get_document_evidence_batch"):
                evidence_rows = list(
                    self.qdrant_service.get_document_evidence_batch(
                        document_ids=sorted(document_ids),
                        chunk_ids=sorted(chunk_ids),
                    )
                    or []
                )
            elif hasattr(self.qdrant_service, "get_document_evidence"):
                for document_id in sorted(document_ids):
                    evidence_rows.extend(self.qdrant_service.get_document_evidence(document_id) or [])
        except Exception:
            logger.exception("retrieval_metadata_enrichment_failed")
            return

        filename_rows: list[tuple[Any, Any]] = []
        try:
            document_uuid_ids = [UUID(doc_id) for doc_id in sorted(document_ids)]
            filename_rows = (
                self.db.query(Document.id, Document.filename)
                .filter(Document.id.in_(document_uuid_ids))
                .all()
            )
        except Exception:
            logger.info("retrieval_source_title_enrichment_skipped")

        citation_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        for row in citation_rows:
            doc_id = str(row.get("document_id", "")).strip()
            chunk_id = str(row.get("chunk_id", "")).strip()
            if not doc_id or not chunk_id:
                continue
            key = (doc_id, chunk_id)
            if key not in citation_by_key:
                citation_by_key[key] = row

        evidence_by_key: dict[tuple[str, str], dict[str, Any]] = {}
        for row in evidence_rows:
            doc_id = str(row.get("document_id", "")).strip()
            chunk_id = str(row.get("chunk_id", "")).strip()
            if not doc_id or not chunk_id:
                continue
            key = (doc_id, chunk_id)
            if key not in evidence_by_key:
                evidence_by_key[key] = row

        filename_by_doc_id = {
            str(doc_id): str(filename or "")
            for doc_id, filename in filename_rows
        }

        for item in chunks:
            key = (str(item.get("document_id", "")), str(item.get("chunk_id", "")))

            citation = citation_by_key.get(key)
            if citation is not None:
                citation_page = citation.get("page_number")
                item["citation"] = {
                    "block_id": str(citation.get("block_id", "")),
                    "source_type": str(citation.get("source_type", "")),
                    "snippet": str(citation.get("snippet", "")),
                    "page_number": int(citation_page or 0),
                }
                if citation_page is not None:
                    item["page_number"] = int(citation_page)
                item["snippet"] = str(citation.get("snippet", ""))
                item["source_type"] = str(citation.get("source_type", ""))

            evidence = evidence_by_key.get(key)
            if evidence is not None:
                evidence_page = evidence.get("page_number")
                item["evidence"] = {
                    "block_id": str(evidence.get("block_id", "")),
                    "source_type": str(evidence.get("source_type", "")),
                    "snippet": str(evidence.get("snippet", "")),
                    "source_hash": str(evidence.get("source_hash", "")),
                    "page_number": int(evidence_page or 0),
                }
                if evidence_page is not None:
                    item["page_number"] = int(evidence_page)

            source_title = filename_by_doc_id.get(str(item.get("document_id", "")))
            if source_title:
                item["source_title"] = source_title
