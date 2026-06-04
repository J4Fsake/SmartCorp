import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.database import Base


class DocumentCitation(Base):
    __tablename__ = "document_citations"
    __table_args__ = (
        UniqueConstraint("document_id", "chunk_id", name="uq_document_citations_document_chunk"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id = Column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    document_version_id = Column(String, nullable=False, index=True)
    chunk_id = Column(String, nullable=False, index=True)
    block_id = Column(String, nullable=False, index=True)
    page_number = Column(Integer, nullable=True)
    source_type = Column(String, nullable=False)
    snippet = Column(String, nullable=False)
    source_hash = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    document = relationship("Document", back_populates="citations")
