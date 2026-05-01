from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from openai import OpenAI
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.chatbot_contract import ChatbotContractService
from app.core.chatbot_flow import ChatGraphDeps, ChatbotFlowBuilder
from app.core.config import get_settings
from app.core.dependencies import get_current_user, get_qdrant_service
from app.core.langgraph_flow import init_chat_state
from app.core.retrieval import RetrievalService
from app.db.database import get_db
from app.model.user import User
from app.services.embedding_service import EmbeddingService
from app.services.qdrant_service import QdrantService

settings = get_settings()

router = APIRouter(prefix="/chatbot", tags=["chatbot"])


class ChatbotAskRequest(BaseModel):
    session_id: str | None = Field(default=None, description="Existing chat session identifier")
    message: str = Field(min_length=1, description="User question or message")


class ChatbotCitationResponse(BaseModel):
    citation_no: int
    document_id: str
    page_number: int
    chunk_text: str
    chunk_id: str
    source_title: str


class ChatbotAskResponse(BaseModel):
    session_id: str
    status: str
    route: str
    answer: str
    citations: list[ChatbotCitationResponse]
    resolution_reason: str | None = None
    grade: str | None = None
    retry_count: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


def _build_embedding_service() -> EmbeddingService:
    if not settings.OPENAI_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OPENAI_API_KEY is required for chatbot embedding service",
        )
    client = OpenAI(api_key=settings.OPENAI_API_KEY)
    return EmbeddingService(client=client, _sparse_model=None)


def _build_retrieval_service(db: Session, qdrant_service: QdrantService) -> RetrievalService:
    return RetrievalService(
        db=db,
        qdrant_service=qdrant_service,
        embedding_service=_build_embedding_service(),
    )


@router.post("/ask", response_model=ChatbotAskResponse)
def ask_chatbot(
    payload: ChatbotAskRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    qdrant_service: QdrantService = Depends(get_qdrant_service),
):
    retrieval_service = _build_retrieval_service(db, qdrant_service)
    flow = ChatbotFlowBuilder(
        ChatGraphDeps(
            retrieval_service=retrieval_service,
            user_resolver=lambda _state: current_user,
            answer_builder=None,
        )
    ).build()

    contract = ChatbotContractService.resolve_retrieval_contract(db, current_user)
    state = init_chat_state(
        session_id=payload.session_id or "session-new",
        user_id=str(current_user.id),
        role_id=current_user.role_id,
        role_name=contract.role_name,
        current_query=payload.message,
        retrieval_contract=contract,
    )

    result_state = flow.invoke(state)
    citations = [ChatbotCitationResponse.model_validate(citation) for citation in result_state.get("citations", [])]

    return ChatbotAskResponse(
        session_id=str(result_state.get("session_id", payload.session_id or "session-new")),
        status=str(result_state.get("status", "unknown")),
        route=str(result_state.get("route", "")),
        answer=str(result_state.get("answer", "")),
        citations=citations,
        resolution_reason=result_state.get("resolution_reason"),
        grade=result_state.get("grade"),
        retry_count=result_state.get("retry_count"),
        metadata={
            "retrieval_contract": result_state.get("retrieval_contract", {}),
            "answer_metadata": result_state.get("answer_metadata", {}),
        },
    )
