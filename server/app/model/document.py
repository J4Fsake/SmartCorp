import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.database import Base
from app.model.document_citation import DocumentCitation
from app.model.document_evidence import DocumentEvidence
from app.model.ingestion_job import IngestionJob


class Document(Base):
    __tablename__ = "documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)

    filename = Column(String, nullable=False)
    file_url = Column(String, nullable=False)
    file_hash = Column(String, nullable=True, index=True)
    mime_type = Column(String, nullable=True)
    file_size_bytes = Column(Integer, nullable=True)
    effective_date = Column(DateTime(timezone=True), nullable=True)

    status = Column(String, nullable=False, default="pending", server_default="pending")
    error_message = Column(Text, nullable=True)
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    user = relationship("User", back_populates="documents")
    permissions = relationship("DocumentPermission", back_populates="document", cascade="all, delete-orphan")
    memberships = relationship("DocumentMembership", back_populates="document", cascade="all, delete-orphan")
    citations = relationship("DocumentCitation", back_populates="document", cascade="all, delete-orphan")
    evidence = relationship("DocumentEvidence", back_populates="document", cascade="all, delete-orphan")
    ingestion_jobs = relationship("IngestionJob", back_populates="document", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_documents_user_status", "user_id", "status"),
        Index("idx_documents_effective_date", "effective_date"),
        Index("uq_documents_file_hash_active", "file_hash", unique=True, postgresql_where=text("deleted_at IS NULL")),
    )
