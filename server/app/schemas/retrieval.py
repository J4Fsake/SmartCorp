from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


ChatStatus = Literal["success", "abstain", "clarify", "partial_success", "error"]
AbstainReason = Literal["no_context", "low_confidence"]


class ChunkCitationMetadata(BaseModel):
    block_id: str = ""
    source_type: str = ""
    snippet: str = ""
    page_number: int = 0


class ChunkEvidenceMetadata(BaseModel):
    block_id: str = ""
    source_type: str = ""
    snippet: str = ""
    source_hash: str = ""
    page_number: int = 0


class RetrievalChunkResponse(BaseModel):
    chunk_id: str
    document_id: str
    content: str
    page_number: int = 0
    normalized_score: float = Field(ge=0.0, le=1.0)
    is_fallback: bool = False
    citation: ChunkCitationMetadata | None = None
    evidence: ChunkEvidenceMetadata | None = None


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=10, ge=1, le=50)


class RetrieveResponse(BaseModel):
    query: str
    chunks: list[RetrievalChunkResponse] = Field(default_factory=list)
    total: int = 0


class ChatError(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ChatCitationResponse(BaseModel):
    citation_no: int = 0
    document_id: str
    chunk_id: str
    page_number: int = 0
    source_title: str | None = None
    snippet: str | None = None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    thread_id: str | None = None
    stream: bool = False


class ChatResponse(BaseModel):
    status: ChatStatus
    thread_id: str
    answer: str | None = None
    citations: list[ChatCitationResponse] = Field(default_factory=list)
    retrieved_chunks: list[RetrievalChunkResponse] = Field(default_factory=list)
    partial_success: bool = False
    abstain: bool = False
    clarify: bool = False
    clarification_prompt: str | None = None
    abstain_reason: AbstainReason | None = None
    error: ChatError | None = None
