import time
from typing import List, Optional
from uuid import UUID, uuid4

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import InterfaceError, OperationalError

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
            citation_values = []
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
                citation_values.append({
                    "id": uuid4(),
                    "document_id": document_id,
                    "document_version_id": document_version_id,
                    "page_number": item.page_number,
                    "chunk_id": chunk_id,
                    "block_id": block_id,
                    "source_type": str(source_type),
                    "snippet": snippet,
                    "source_hash": getattr(item, "source_hash", None),
                })

            evidence_values = []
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
                evidence_values.append({
                    "id": uuid4(),
                    "document_id": document_id,
                    "document_version_id": document_version_id,
                    "page_number": item.page_number,
                    "chunk_id": chunk_id,
                    "block_id": block_id,
                    "source_type": str(getattr(item, "source_type", "text")),
                    "snippet": getattr(item, "snippet", "") or "",
                    "source_hash": source_hash,
                })

            if citation_values:
                stmt = pg_insert(DocumentCitation).values(citation_values)
                stmt = stmt.on_conflict_do_update(
                    constraint="uq_document_citations_document_chunk",
                    set_={
                        "document_version_id": stmt.excluded.document_version_id,
                        "page_number": stmt.excluded.page_number,
                        "block_id": stmt.excluded.block_id,
                        "source_type": stmt.excluded.source_type,
                        "snippet": stmt.excluded.snippet,
                        "source_hash": stmt.excluded.source_hash,
                    },
                )
                db.execute(stmt)

            if evidence_values:
                stmt = pg_insert(DocumentEvidence).values(evidence_values)
                stmt = stmt.on_conflict_do_update(
                    constraint="uq_document_evidence_document_chunk",
                    set_={
                        "document_version_id": stmt.excluded.document_version_id,
                        "page_number": stmt.excluded.page_number,
                        "block_id": stmt.excluded.block_id,
                        "source_type": stmt.excluded.source_type,
                        "snippet": stmt.excluded.snippet,
                        "source_hash": stmt.excluded.source_hash,
                    },
                )
                db.execute(stmt)

            db.commit()
            return {
                "citations": len(citation_values),
                "evidence": len(evidence_values),
            }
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
        document_ids: Optional[List[str]] = None,
    ):
        body = HybridSearchRequest(
            dense_vector=dense_vector,
            sparse_indices=sparse_indices,
            sparse_values=sparse_values,
            dense_limit=dense_limit,
            sparse_limit=sparse_limit,
            limit=limit,
            role_allowed=role_allowed,
            document_ids=document_ids,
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
        rows = self.get_document_citations_batch(document_ids=[document_id], chunk_ids=None)
        return [row for row in rows if row.get("document_id") == str(document_id)]

    def get_document_citations_batch(self, document_ids: List[str], chunk_ids: Optional[List[str]] = None):
        normalized_doc_ids: list[UUID] = []
        for doc_id in document_ids:
            try:
                normalized_doc_ids.append(UUID(str(doc_id)))
            except Exception:
                continue
        if not normalized_doc_ids:
            return []

        normalized_chunk_ids = sorted({str(chunk_id).strip() for chunk_id in (chunk_ids or []) if str(chunk_id).strip()})
        db = SessionLocal()
        try:
            query = db.query(DocumentCitation).filter(DocumentCitation.document_id.in_(normalized_doc_ids))
            if normalized_chunk_ids:
                query = query.filter(DocumentCitation.chunk_id.in_(normalized_chunk_ids))
            citations = query.all()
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
        rows = self.get_document_evidence_batch(document_ids=[document_id], chunk_ids=None)
        return [row for row in rows if row.get("document_id") == str(document_id)]

    def get_document_evidence_batch(self, document_ids: List[str], chunk_ids: Optional[List[str]] = None):
        normalized_doc_ids: list[UUID] = []
        for doc_id in document_ids:
            try:
                normalized_doc_ids.append(UUID(str(doc_id)))
            except Exception:
                continue
        if not normalized_doc_ids:
            return []

        normalized_chunk_ids = sorted({str(chunk_id).strip() for chunk_id in (chunk_ids or []) if str(chunk_id).strip()})
        db = SessionLocal()
        try:
            query = db.query(DocumentEvidence).filter(DocumentEvidence.document_id.in_(normalized_doc_ids))
            if normalized_chunk_ids:
                query = query.filter(DocumentEvidence.chunk_id.in_(normalized_chunk_ids))
            evidence_rows = query.all()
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


def extract_point_ids_from_scroll_result(result: object) -> list[str]:
    point_ids: list[str] = []
    if not isinstance(result, dict):
        return point_ids
    points = (
        result.get("result", {}).get("points", [])
        or result.get("points", [])
        or []
    )
    for point in points:
        if isinstance(point, dict) and point.get("id") is not None:
            point_ids.append(str(point["id"]))
    return point_ids


def delete_document_qdrant_payload(
    document_id: str,
    *,
    qdrant_service: "QdrantService | None" = None,
    scroll_limit: int = 1000,
) -> int:
    """Delete all Qdrant points for document_id via paginated scroll/delete."""
    if qdrant_service is None:
        from app.core.config import get_settings

        settings = get_settings()
        qdrant_service = QdrantService(host=settings.QDRANT_HOST, collection=settings.QDRANT_COLLECTION)

    filter_query = {"must": [{"key": "document_id", "match": {"value": str(document_id)}}]}
    deleted_total = 0
    while True:
        result = qdrant_service.scroll(filter_query=filter_query, limit=scroll_limit)
        point_ids = extract_point_ids_from_scroll_result(result)
        if not point_ids:
            break
        qdrant_service.delete_points(point_ids)
        deleted_total += len(point_ids)
    return deleted_total
