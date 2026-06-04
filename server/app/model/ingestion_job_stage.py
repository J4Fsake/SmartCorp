import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.database import Base


class IngestionJobStage(Base):
    __tablename__ = "ingestion_job_stages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    job_id = Column(UUID(as_uuid=True), ForeignKey("ingestion_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    stage_name = Column(String, nullable=False)
    status = Column(String, nullable=False, default="pending", server_default="pending")
    attempt = Column(Integer, nullable=False, default=0, server_default="0")
    is_retryable = Column(Boolean, nullable=False, default=False, server_default="false")
    error_code = Column(String, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Integer, nullable=True)
    output_json = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    job = relationship("IngestionJob", back_populates="stages")

    __table_args__ = (
        Index("ix_ingestion_job_stages_job_stage", "job_id", "stage_name"),
        Index("ix_ingestion_job_stages_job_status", "job_id", "status"),
    )
