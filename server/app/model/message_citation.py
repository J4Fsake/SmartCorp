import uuid

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.db.database import Base


class MessageCitation(Base):
    __tablename__ = "message_citations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    message_id = Column(UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, index=True)
    # Plain value — no FK cascade to documents so citations survive document deletion
    document_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    document_version_id = Column(String, nullable=True)
    chunk_id = Column(String, nullable=False)
    block_id = Column(String, nullable=True)
    citation_no = Column(Integer, nullable=False)
    page_number = Column(Integer, nullable=True)
    source_title = Column(String, nullable=True)
    snippet = Column(Text, nullable=True)
    is_orphaned = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    message = relationship("Message", back_populates="citations")
