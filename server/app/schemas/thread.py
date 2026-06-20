from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ThreadListItem(BaseModel):
    id: str
    title: str | None = None
    updated_at: datetime


class ThreadListResponse(BaseModel):
    threads: list[ThreadListItem]
    total: int


class CitationOut(BaseModel):
    citation_no: int
    is_orphaned: bool
    # Present when not orphaned
    document_id: str | None = None
    document_version_id: str | None = None
    chunk_id: str | None = None
    block_id: str | None = None
    page_number: int | None = None
    source_title: str | None = None
    snippet: str | None = None


class MessageOut(BaseModel):
    id: str
    role: str
    content: str
    is_redacted: bool = False
    citations: list[CitationOut] = Field(default_factory=list)
    created_at: str | None = None


class ThreadDetailResponse(BaseModel):
    id: str
    title: str | None = None
    created_at: datetime
    updated_at: datetime
    messages: list[MessageOut]
    has_more: bool = False
    next_cursor: str | None = None
