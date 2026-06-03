import time
from typing import List, Optional

from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError

from app.core.qdrant_api import QdrantAPI
from app.core.document_version_contract import build_version_ref
from app.db.database import SessionLocal
from app.model.document_citation import DocumentCitation
from app.model.document_evidence import DocumentEvidence
from app.schemas.qdrant_schema import (
    Citation,
    CitationBundle,
    DeletePointsRequest,
    Evidence,
    HybridSearchRequest,
    Point,
)


class QdrantService:
    def __init__(self, host: str, collection: str):
        self.qdrant = QdrantAPI(host, collection)

    @staticmethod
    def _is_transient_db_error(exc: Exception) -> bool:
        text = str(exc).lower()
        markers = (
            "ssl connection has been closed unexpectedly",
            "server closed the connection unexpectedly",
            "connection reset by peer",
            "could not receive data from server",
            "connection not open",
            "connection refused",
            "terminating connection",
            "closed the connection",
        )
        return any(marker in text for marker in markers)

    def _replace_document_citations_and_evidence_once(
        self,
        document_id: str,
        document_version_id: str,
        citations: List[Citation],
        evidence: List[Evidence],
    ):
        db = SessionLocal()
        try:
            citation_rows = []
            for item in citations:
                snippet = getattr(item, "snippet", None)
                if not snippet:
                    raise ValueError("citation.snippet is required")
                chunk_id = getattr(item, "chunk_id", None)
                if not chunk_id:
                    raise ValueError("citation.chunk_id is required")
                source_type = getattr(item, "source_type", None)
                if not source_type:
                    raise ValueError("citation.source_type is required")
                block_id = getattr(item, "block_id", None)
                if not block_id:
                    raise ValueError("citation.block_id is required")
                normalized = DocumentCitation(
                    document_id=document_id,
                    page_number=item.page_number,
                    chunk_id=chunk_id,
                    block_id=block_id,
                    source_type=str(source_type),
                    snippet=snippet,
                )
                citation_rows.append(normalized)

            evidence_rows = []
            for item in evidence:
                source_hash = getattr(item, "source_hash", None)
                if not source_hash:
                    raise ValueError("evidence.source_hash is required")
                chunk_id = getattr(item, "chunk_id", None)
                if not chunk_id:
                    raise ValueError("evidence.chunk_id is required")
                block_id = getattr(item, "block_id", None)
                if not block_id:
                    raise ValueError("evidence.block_id is required")
                normalized = DocumentEvidence(
                    document_id=document_id,
                    page_number=item.page_number,
                    chunk_id=chunk_id,
                    block_id=block_id,
                    source_type=str(getattr(item, "source_type", "text")),
                    snippet=getattr(item, "snippet", "") or "",
                    source_hash=source_hash,
                )
                evidence_rows.append(normalized)

            for row in citation_rows:
                existing = (
                    db.query(DocumentCitation)
                    .filter(
                        DocumentCitation.document_id == row.document_id,
                        DocumentCitation.chunk_id == row.chunk_id,
                    )
                    .one_or_none()
                )
                if existing is None:
                    db.add(row)
                else:
                    existing.page_number = row.page_number
                    existing.source_type = row.source_type

            for row in evidence_rows:
                existing = (
                    db.query(DocumentEvidence)
                    .filter(
                        DocumentEvidence.document_id == row.document_id,
                        DocumentEvidence.chunk_id == row.chunk_id,
                    )
                    .one_or_none()
                )
                if existing is None:
                    db.add(row)
                else:
                    existing.page_number = row.page_number
                    existing.source_hash = row.source_hash

            db.flush()
            db.commit()
            return {
                "citations": len(citation_rows),
                "evidence": len(evidence_rows),
            }
        except IntegrityError:
            db.rollback()
            raise
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    # -------- Collection --------

    def create_collection(self, vector_size: int = 768):
        return self.qdrant.create_collection(vector_size)

    def delete_collection(self):
        return self.qdrant.delete_collection()

    def get_collection_info(self):
        return self.qdrant.get_collection_info()

    def create_snapshot(self):
        return self.qdrant.create_snapshot()

    # -------- Points --------

    def upsert_points(self, points: List[Point], batch_size: int | None = None):
        if not points:
            raise ValueError("Points list is empty")

        if batch_size is None or batch_size <= 0 or batch_size >= len(points):
            return self.qdrant.upsert_points(points)

        last_result = None
        for idx in range(0, len(points), batch_size):
            batch = points[idx : idx + batch_size]
            last_result = self.qdrant.upsert_points(batch)
            del batch

        return last_result

    def upsert_point_batch(self, points: List[Point]):
        if not points:
            return None
        return self.qdrant.upsert_points(points)

    def delete_points(self, ids: List[str]):
        body = DeletePointsRequest(ids=ids)
        return self.qdrant.delete_points(body)

    def count_points(self):
        return self.qdrant.count_points()
    
    def build_point_from_chunk(
        self,
        chunk: dict,
        document_id: str,
        document_version_id: str,
        dense_vector: List[float],
        sparse_indices: List[int],
        sparse_values: List[float],
        role_allowed: Optional[List[str]] = None,
        upload_date: Optional[int] = None,
        effective_date: Optional[int] = None,
    ) -> Point:
        version_ref = build_version_ref(document_id=document_id, document_version_id=document_version_id)
        return Point.from_chunk(
            chunk=chunk,
            document_id=version_ref.document_id,
            document_version_id=version_ref.document_version_id,
            dense_vector=dense_vector,
            sparse_indices=sparse_indices,
            sparse_values=sparse_values,
            role_allowed=role_allowed,
            upload_date=upload_date,
            effective_date=effective_date,
        )

    def build_citation_from_chunk(
        self,
        chunk: dict,
        document_id: str,
        document_version_id: str,
        upload_date: Optional[int] = None,
        effective_date: Optional[int] = None,
    ) -> Citation:
        version_ref = build_version_ref(document_id=document_id, document_version_id=document_version_id)
        if upload_date is None:
            upload_date = 0
        if effective_date is None:
            effective_date = upload_date
        _, citation, _ = Point._normalize_chunk_metadata(
            chunk=chunk,
            document_id=version_ref.document_id,
            document_version_id=version_ref.document_version_id,
            upload_date=upload_date,
            effective_date=effective_date,
            role_allowed=None,
        )
        return citation

    def build_evidence_from_chunk(
        self,
        chunk: dict,
        document_id: str,
        document_version_id: str,
        upload_date: Optional[int] = None,
        effective_date: Optional[int] = None,
    ) -> Evidence:
        version_ref = build_version_ref(document_id=document_id, document_version_id=document_version_id)
        if upload_date is None:
            upload_date = 0
        if effective_date is None:
            effective_date = upload_date
        _, _, evidence = Point._normalize_chunk_metadata(
            chunk=chunk,
            document_id=version_ref.document_id,
            document_version_id=version_ref.document_version_id,
            upload_date=upload_date,
            effective_date=effective_date,
            role_allowed=None,
        )
        return evidence

    def normalize_citation_bundle(
        self,
        chunks: List[dict],
        document_id: str,
        document_version_id: str,
        upload_date: Optional[int] = None,
        effective_date: Optional[int] = None,
    ) -> CitationBundle:
        version_ref = build_version_ref(document_id=document_id, document_version_id=document_version_id)
        if upload_date is None:
            upload_date = 0
        if effective_date is None:
            effective_date = upload_date

        citations: list[Citation] = []
        evidence: list[Evidence] = []
        for chunk in chunks:
            _, citation, evidence_item = Point._normalize_chunk_metadata(
                chunk=chunk,
                document_id=version_ref.document_id,
                document_version_id=version_ref.document_version_id,
                upload_date=upload_date,
                effective_date=effective_date,
                role_allowed=None,
            )
            citations.append(citation)
            evidence.append(evidence_item)

        return CitationBundle(citations=citations, evidence=evidence)

    # -------- Search --------

    def hybrid_search(
        self,
        dense_vector: List[float],
        sparse_indices: List[int],
        sparse_values: List[float],
        dense_limit: int = 20,
        sparse_limit: int = 20,
        limit: int = 10,
        role_allowed: Optional[List[str]] = None,
    ):
        body = HybridSearchRequest(
            dense_vector=dense_vector,
            sparse_indices=sparse_indices,
            sparse_values=sparse_values,
            dense_limit=dense_limit,
            sparse_limit=sparse_limit,
            limit=limit,
            role_allowed=role_allowed,
        )
        return self.qdrant.hybrid_search(body)

    def scroll(self, filter_query: Optional[dict] = None, limit: int = 10):
        return self.qdrant.scroll(filter_query, limit)

    def recommend(self, positive_ids: List[str], limit: int = 5):
        return self.qdrant.recommend(positive_ids, limit)

    # -------- Payload --------

    def create_payload_index(self, field_name: str, field_type: str = "keyword"):
        return self.qdrant.create_payload_index(field_name, field_type)

    def update_document_role_allowed(
        self,
        document_id: str,
        role_allowed: List[str],
        timeout_seconds: Optional[float] = None,
    ):
        return self.qdrant.set_role_allowed_for_document(
            document_id=document_id,
            role_allowed=role_allowed,
            timeout_seconds=timeout_seconds,
        )

    # -------- Citation / Evidence persistence --------

    def replace_document_citations_and_evidence(
        self,
        document_id: str,
        document_version_id: str,
        citations: List[Citation],
        evidence: List[Evidence],
        max_retries: int = 2,
        base_backoff_seconds: float = 0.5,
    ):
        attempts = max(1, max_retries + 1)
        last_error: Exception | None = None

        version_ref = build_version_ref(document_id=document_id, document_version_id=document_version_id)

        for attempt in range(attempts):
            try:
                return self._replace_document_citations_and_evidence_once(
                    document_id=version_ref.document_id,
                    document_version_id=version_ref.document_version_id,
                    citations=citations,
                    evidence=evidence,
                )
            except (OperationalError, InterfaceError) as exc:
                last_error = exc
                is_last = attempt >= attempts - 1
                if is_last or not self._is_transient_db_error(exc):
                    raise
                time.sleep(base_backoff_seconds * (2**attempt))

        if last_error is not None:
            raise last_error

        return {"citations": 0, "evidence": 0}

    def get_document_citations(self, document_id: str):
        db = SessionLocal()
        try:
            citations = db.query(DocumentCitation).filter(DocumentCitation.document_id == document_id).all()
            return [
                {
                    "document_id": str(item.document_id),
                    "page_number": item.page_number,
                    "source_type": item.source_type,
                    "chunk_id": item.chunk_id,
                    "block_id": item.block_id,
                    "snippet": item.snippet,
                    "created_at": item.created_at,
                }
                for item in citations
            ]
        finally:
            db.close()

    def get_document_evidence(self, document_id: str):
        db = SessionLocal()
        try:
            evidence_rows = db.query(DocumentEvidence).filter(DocumentEvidence.document_id == document_id).all()
            return [
                {
                    "document_id": str(item.document_id),
                    "page_number": item.page_number,
                    "chunk_id": item.chunk_id,
                    "block_id": item.block_id,
                    "source_hash": item.source_hash,
                    "created_at": item.created_at,
                }
                for item in evidence_rows
            ]
        finally:
            db.close()
