import uuid

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.database import Base


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id = Column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    correlation_id = Column(String, nullable=False, unique=True, index=True)
    status = Column(String, nullable=False, default="queued", server_default="queued")
    current_stage = Column(String, nullable=True)
    stage_order = Column(Integer, nullable=False, default=0, server_default="0")
    last_error = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    document = relationship("Document", back_populates="ingestion_jobs")
    stages = relationship("IngestionJobStage", back_populates="job", cascade="all, delete-orphan", lazy="selectin")

    __table_args__ = (Index("ix_ingestion_jobs_document_status", "document_id", "status"),)
