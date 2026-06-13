from enum import Enum
from pydantic import BaseModel, model_validator, Field
from datetime import datetime, timezone
from typing import ClassVar, List, Optional
import uuid

from app.core.config import get_settings
from app.core.document_version_contract import build_version_ref


class ChunkType(str, Enum):
    TEXT = "text"
    TABLE = "table"
    IMAGE = "image"
    OCR = "ocr"
    FIGURE = "figure"


class SparseVector(BaseModel):
    indices: List[int]
    values: List[float]

    @model_validator(mode="after")
    def check_lengths_match(self) -> "SparseVector":
        if len(self.indices) != len(self.values):
            raise ValueError("indices and values must have the same length")
        return self


class Vector(BaseModel):
    dense: List[float]
    sparse: SparseVector


class CitationMetadata(BaseModel):
    document_id: str
    document_version_id: str
    page_number: int
    block_id: str
    snippet: str
    source_type: str
    source_hash: Optional[str] = None


class EvidenceMetadata(BaseModel):
    source_type: str
    snippet: str
    source_hash: str


class ArtifactMetadata(BaseModel):
    table_url: Optional[str] = None
    image_url: Optional[str] = None
    artifact_ref: Optional[str] = None


class Payload(BaseModel):
    citation: CitationMetadata
    evidence: EvidenceMetadata
    artifact: ArtifactMetadata = Field(default_factory=ArtifactMetadata)

    role_allowed: List[str]
    owner_id: Optional[str] = None
    workspace_id: Optional[str] = None
    tenant_id: Optional[str] = None
    content_hash: Optional[str] = None
    source_filename: Optional[str] = None
    source_hash: Optional[str] = None
    content: str
    type: ChunkType
    parent_id: str
    order: int
    chunk_id: Optional[str] = None
    file_url: Optional[str] = None

    is_active: bool = True
    active_version: Optional[bool] = None
    archived_version: Optional[bool] = None
    upload_date: int = Field(default_factory=lambda: int(datetime.now(timezone.utc).timestamp()))
    effective_date: int = Field(default_factory=lambda: int(datetime.now(timezone.utc).timestamp()))


class DocumentRecord(BaseModel):
    document_id: str
    filename: Optional[str] = None
    file_size_bytes: Optional[int] = None
    page_count: Optional[int] = None
    table_count: Optional[int] = None
    ocr_region_count: Optional[int] = None
    correlation_id: Optional[str] = None


class PageRecord(BaseModel):
    document_id: str
    page_number: int
    has_tables: bool = False
    has_images: bool = False
    extraction_status: Optional[str] = None


class BlockRecord(BaseModel):
    id: str
    document_id: str
    page_number: int
    source_type: str
    text: str
    confidence: Optional[float] = None
    bbox: Optional[List[float]] = None
    source_hash: Optional[str] = None
    artifact_ref: Optional[str] = None


class Citation(BaseModel):
    document_id: str
    document_version_id: str
    page_number: int
    char_start_index: Optional[int] = None
    char_end_index: Optional[int] = None
    source_type: ChunkType | str
    snippet: str
    block_id: str
    confidence: Optional[float] = None
    bbox: Optional[List[float]] = None
    source_hash: Optional[str] = None
    file_url: Optional[str] = None
    parent_id: Optional[str] = None
    chunk_id: Optional[str] = None
    chunk_order: Optional[int] = None


class Evidence(BaseModel):
    document_id: str
    document_version_id: str
    chunk_id: str
    block_id: str
    page_number: Optional[int] = None
    source_type: ChunkType | str
    snippet: str
    source_hash: str


class CitationBundle(BaseModel):
    citations: List[Citation]
    evidence: List[Evidence]


class Point(BaseModel):
    _DEFAULT_ALLOWED_ROLES: ClassVar[List[str]] = get_settings().ingestion_default_allowed_roles

    id: str
    vector: Vector
    payload: Payload

    @staticmethod
    def _first_non_empty_string(value: object) -> Optional[str]:
        if value is None:
            return None

        if isinstance(value, str):
            value = value.strip()
            return value or None

        if isinstance(value, list):
            for item in value:
                if item is None:
                    continue
                item_str = str(item).strip()
                if item_str:
                    return item_str
            return None

        value_str = str(value).strip()
        return value_str or None

    @classmethod
    def _resolve_source_type(cls, chunk: dict) -> str:
        source_type = cls._first_non_empty_string(chunk.get("type"))
        if not source_type:
            source_type = cls._first_non_empty_string(chunk.get("source_type"))
        return source_type or ChunkType.TEXT.value

    @classmethod
    def _validate_required_citation_fields(cls, citation: Citation) -> Citation:
        citation = cls.validate_citation_payload(citation)
        if citation.source_type is None:
            raise ValueError("citation.source_type is required")
        if not citation.snippet:
            raise ValueError("citation.snippet is required")
        return citation

    @classmethod
    def _validate_required_evidence_fields(cls, evidence: Evidence) -> Evidence:
        evidence = cls.validate_evidence_payload(evidence)
        if evidence.source_type is None:
            raise ValueError("evidence.source_type is required")
        return evidence

    @classmethod
    def validate_citation_payload(cls, citation: Citation) -> Citation:
        if not citation.document_id:
            raise ValueError("citation.document_id is required")
        if not citation.document_version_id:
            raise ValueError("citation.document_version_id is required")
        if not citation.block_id:
            raise ValueError("citation.block_id is required")
        if citation.page_number is None:
            raise ValueError("citation.page_number is required")
        if not citation.source_type:
            raise ValueError("citation.source_type is required")
        if not citation.snippet:
            raise ValueError("citation.snippet is required")
        if not citation.chunk_id:
            raise ValueError("citation.chunk_id is required")
        return citation

    @classmethod
    def validate_evidence_payload(cls, evidence: Evidence) -> Evidence:
        if not evidence.document_id:
            raise ValueError("evidence.document_id is required")
        if not evidence.document_version_id:
            raise ValueError("evidence.document_version_id is required")
        if not evidence.chunk_id:
            raise ValueError("evidence.chunk_id is required")
        if not evidence.block_id:
            raise ValueError("evidence.block_id is required")
        if not evidence.source_type:
            raise ValueError("evidence.source_type is required")
        if not evidence.snippet:
            raise ValueError("evidence.snippet is required")
        if not evidence.source_hash:
            raise ValueError("evidence.source_hash is required")
        return evidence

    @staticmethod
    def _normalize_chunk_metadata(
        chunk: dict,
        document_id: str,
        document_version_id: str,
        upload_date: int,
        effective_date: int,
        role_allowed: Optional[List[str]],
    ) -> tuple[Payload, Citation, Evidence]:
        version_ref = build_version_ref(
            document_id=document_id,
            document_version_id=document_version_id,
        )
        document_id = version_ref.document_id
        document_version_id = version_ref.document_version_id
        page_number = int(chunk.get("page", 0) or 0)
        chunk_type_value = chunk.get("type", ChunkType.TEXT.value)
        try:
            chunk_type = ChunkType(chunk_type_value)
        except ValueError:
            chunk_type = ChunkType.TEXT

        table_url_value = None
        image_url_value = None

        if chunk_type == ChunkType.TABLE:
            table_url_value = Point._first_non_empty_string(chunk.get("table_url"))
            if not table_url_value:
                table_url_value = Point._first_non_empty_string(chunk.get("raw_table"))

        if chunk_type in {ChunkType.IMAGE, ChunkType.OCR, ChunkType.FIGURE}:
            image_url_value = Point._first_non_empty_string(chunk.get("image_url"))
            if not image_url_value:
                image_url_value = Point._first_non_empty_string(chunk.get("image_b64"))

        block_id = Point._first_non_empty_string(chunk.get("block_id")) or f"{document_id}:{page_number}:{int(chunk.get('order', 0) or 0)}"
        snippet = Point._first_non_empty_string(chunk.get("snippet")) or str(chunk.get("text", ""))[:500]
        source_type = Point._resolve_source_type(chunk)
        source_hash = Point._first_non_empty_string(chunk.get("source_hash"))
        bbox = chunk.get("bbox")
        if bbox is not None and not isinstance(bbox, list):
            bbox = None
        artifact_ref = Point._first_non_empty_string(chunk.get("artifact_ref"))

        file_url = Point._first_non_empty_string(chunk.get("file_url"))
        parent_id = Point._first_non_empty_string(chunk.get("parent_id"))
        chunk_id = Point._first_non_empty_string(chunk.get("chunk_id"))
        chunk_order = int(chunk.get("order", 0) or 0)

        resolved_roles = role_allowed if role_allowed is not None else chunk.get("role_allowed")
        if not resolved_roles:
            resolved_roles = list(Point._DEFAULT_ALLOWED_ROLES)
        if not resolved_roles:
            raise ValueError("role_allowed is required for safe retrieval payloads")

        resolved_source_hash = source_hash or Point._first_non_empty_string(chunk.get("content_hash")) or f"{document_id}:{chunk_id}:{chunk_order}"

        payload = Payload(
            citation=CitationMetadata(
                document_id=document_id,
                document_version_id=document_version_id,
                page_number=page_number,
                block_id=block_id,
                snippet=snippet,
                source_type=source_type,
                source_hash=resolved_source_hash,
            ),
            evidence=EvidenceMetadata(
                source_type=source_type,
                snippet=snippet,
                source_hash=resolved_source_hash,
            ),
            artifact=ArtifactMetadata(
                table_url=table_url_value,
                image_url=image_url_value,
                artifact_ref=artifact_ref,
            ),
            role_allowed=resolved_roles,
            content=str(chunk.get("text", "")),
            type=chunk_type,
            parent_id=parent_id or "",
            order=chunk_order,
            chunk_id=chunk_id,
            file_url=file_url,
            source_filename=Point._first_non_empty_string(chunk.get("source_filename")),
            is_active=True,
            upload_date=upload_date,
            effective_date=effective_date,
        )

        citation = Point._validate_required_citation_fields(Citation(
            document_id=document_id,
            document_version_id=document_version_id,
            page_number=page_number,
            source_type=source_type,
            snippet=snippet,
            block_id=block_id,
            source_hash=resolved_source_hash,
            chunk_id=chunk_id,
        ))

        evidence = Point._validate_required_evidence_fields(Evidence(
            document_id=document_id,
            document_version_id=document_version_id,
            chunk_id=chunk_id,
            block_id=block_id,
            page_number=page_number,
            source_type=source_type,
            snippet=snippet,
            source_hash=resolved_source_hash,
        ))

        return payload, citation, evidence

    @classmethod
    def from_chunk(
        cls,
        chunk: dict,
        document_id: str,
        document_version_id: str,
        dense_vector: List[float],
        sparse_indices: List[int],
        sparse_values: List[float],
        role_allowed: Optional[List[str]] = None,
        upload_date: Optional[int] = None,
        effective_date: Optional[int] = None,
    ) -> "Point":
        if role_allowed is None:
            role_allowed = list(cls._DEFAULT_ALLOWED_ROLES)

        if not document_version_id:
            raise ValueError("document_version_id is required for version-aware payloads")

        if upload_date is None:
            upload_date = int(datetime.now(timezone.utc).timestamp())

        if effective_date is None:
            effective_date = upload_date

        payload, _, _ = cls._normalize_chunk_metadata(
            chunk=chunk,
            document_id=document_id,
            document_version_id=document_version_id,
            upload_date=upload_date,
            effective_date=effective_date,
            role_allowed=role_allowed,
        )

        vector = Vector(
            dense=dense_vector,
            sparse=SparseVector(indices=sparse_indices, values=sparse_values),
        )

        return cls(
            id=str(uuid.uuid4()),
            vector=vector,
            payload=payload,
        )


class HybridSearchRequest(BaseModel):
    dense_vector: List[float]
    sparse_indices: List[int]
    sparse_values: List[float]
    dense_limit: int = 20
    sparse_limit: int = 20
    limit: int = 10
    role_allowed: Optional[List[str]] = None
    document_ids: Optional[List[str]] = None


class DeletePointsRequest(BaseModel):
    ids: List[str]
