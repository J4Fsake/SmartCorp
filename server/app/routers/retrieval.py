from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, get_qdrant_service
from app.core.retrieval import RetrievalDependencyError, RetrievalService
from app.db.database import get_db
from app.model.user import User
from app.schemas.retrieval import RetrieveRequest, RetrieveResponse, RetrievalChunkResponse
from app.services.embedding_factory import build_embedding_service
from app.services.embedding_service import EmbeddingService
from app.services.qdrant_service import QdrantService

router = APIRouter(tags=["retrieval"])


def _build_embedding_service() -> EmbeddingService:
    from app.services.gemini_client import is_gemini_api_key_configured

    if not is_gemini_api_key_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GEMINI_API_KEY is required for retrieval embeddings",
        )
    return build_embedding_service()


def _build_retrieval_service(db: Session, qdrant_service: QdrantService) -> RetrievalService:
    return RetrievalService(
        db=db,
        qdrant_service=qdrant_service,
        embedding_service=_build_embedding_service(),
    )


@router.post("/retrieve", response_model=RetrieveResponse)
def retrieve_documents(
    payload: RetrieveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    qdrant_service: QdrantService = Depends(get_qdrant_service),
):
    retrieval_service = _build_retrieval_service(db, qdrant_service)

    try:
        result = retrieval_service.search(
            user=current_user,
            query=payload.query,
            top_k=payload.top_k,
        )
    except RetrievalDependencyError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "code": exc.code,
                "message": exc.message,
                "details": {},
            },
        ) from exc

    chunks = [RetrievalChunkResponse.model_validate(item) for item in result.selected_chunks]
    return RetrieveResponse(
        query=payload.query,
        chunks=chunks,
        total=len(chunks),
    )
