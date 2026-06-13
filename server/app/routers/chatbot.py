from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.chatbot_contract import ChatbotContractService
from app.core.chatbot_flow import ANSWER_SYSTEM_INSTRUCTION, ChatGraphDeps, ChatbotFlowBuilder
from app.core.config import get_settings
from app.core.dependencies import get_current_user, get_qdrant_service
from app.core.langgraph_flow import Route, init_chat_state
from app.core.retrieval import RetrievalService
from app.db.database import SessionLocal, get_db
from app.model.message import Message
from app.model.thread import Thread
from app.model.user import User
from app.schemas.retrieval import (
    ChatCitationResponse,
    ChatError,
    ChatRequest,
    ChatResponse,
    RetrievalChunkResponse,
)
from app.services.embedding_service import EmbeddingService
from app.services.gemini_client import gemini_stream_generate_content
from app.services.qdrant_service import QdrantService

router = APIRouter(prefix="/chatbot", tags=["chatbot"])
logger = logging.getLogger(__name__)


def _build_embedding_service() -> EmbeddingService:
    from app.services.gemini_client import is_gemini_api_key_configured

    if not is_gemini_api_key_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GEMINI_API_KEY is required for the chatbot embedding service",
        )
    return EmbeddingService(client=None, _sparse_model=None)


def _build_retrieval_service(db: Session, qdrant_service: QdrantService) -> RetrievalService:
    return RetrievalService(
        db=db,
        qdrant_service=qdrant_service,
        embedding_service=_build_embedding_service(),
    )


def _resolve_thread_id(*, db: Session | None, current_user: User, requested_thread_id: str | None) -> str:
    if requested_thread_id:
        try:
            thread_uuid = UUID(requested_thread_id)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid thread_id format.") from exc

        if db is not None:
            existing_thread = (
                db.query(Thread)
                .filter(Thread.id == thread_uuid, Thread.user_id == current_user.id)
                .one_or_none()
            )
            if existing_thread is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")
        return str(thread_uuid)

    return str(uuid4())


def _persist_message(
    *,
    db: Session | None,
    current_user: User,
    thread_id: str,
    role: str,
    content: str,
) -> None:
    if db is None:
        return
    try:
        thread_uuid = UUID(thread_id)
    except ValueError:
        return

    thread = (
        db.query(Thread)
        .filter(Thread.id == thread_uuid, Thread.user_id == current_user.id)
        .one_or_none()
    )
    if thread is None:
        thread = Thread(id=thread_uuid, user_id=current_user.id)
        db.add(thread)
        db.flush()

    db.add(Message(thread_id=thread.id, role=role, content=content))
    db.commit()


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _stream_answer(
    *,
    should_persist: bool,
    current_user: User,
    thread_id: str,
    prompt: str,
    citations: list[ChatCitationResponse],
    retrieved_chunks: list[RetrievalChunkResponse],
    started_at: float,
    original_message: str,
    rewritten_query: str,
) -> Iterator[str]:
    yield _sse_event(
        "metadata",
        {
            "thread_id": thread_id,
            "citations": [item.model_dump() for item in citations],
            "retrieved_chunks": [item.model_dump() for item in retrieved_chunks],
        },
    )

    parts: list[str] = []
    stream_failed = False
    try:
        for delta in gemini_stream_generate_content(
            prompt=prompt,
            model=get_settings().GEMINI_CHAT_MODEL,
            temperature=0.2,
            system_instruction=ANSWER_SYSTEM_INSTRUCTION,
        ):
            parts.append(delta)
            yield _sse_event("token", {"delta": delta})
    except Exception as exc:  # noqa: BLE001 - surface any stream failure as partial_success
        stream_failed = True
        yield _sse_event(
            "error",
            {
                "status": "partial_success",
                "partial_success": True,
                "error": {
                    "code": "LLM_GENERATION_FAILED",
                    "message": "Answer generation failed during streaming.",
                    "details": {"error": str(exc)},
                },
            },
        )

    answer_text = "".join(parts).strip()
    final_status = "partial_success" if stream_failed else "success"
    # The request-scoped session is closed before a StreamingResponse body runs
    # (FastAPI >=0.106), so open a fresh session here for the post-stream write.
    if should_persist:
        stream_db = SessionLocal()
        try:
            _persist_message(
                db=stream_db,
                current_user=current_user,
                thread_id=thread_id,
                role="assistant",
                content=answer_text,
            )
        finally:
            stream_db.close()
    yield _sse_event(
        "done",
        {
            "status": final_status,
            "answer": answer_text or None,
            "partial_success": stream_failed,
        },
    )
    latency_ms = int((time.perf_counter() - started_at) * 1000)
    logger.info(
        "chat_audit",
        extra={
            "user_id": str(current_user.id),
            "original_message": original_message,
            "rewritten_query": rewritten_query,
            "thread_id": thread_id,
            "status": final_status,
            "citation_ids": [f"{item.document_id}:{item.chunk_id}" for item in citations],
            "latency_ms": latency_ms,
        },
    )


@router.post("/ask", response_model=ChatResponse)
def ask_chatbot(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    qdrant_service: QdrantService = Depends(get_qdrant_service),
):
    started_at = time.perf_counter()
    thread_id = _resolve_thread_id(
        db=db,
        current_user=current_user,
        requested_thread_id=payload.thread_id,
    )
    _persist_message(
        db=db,
        current_user=current_user,
        thread_id=thread_id,
        role="user",
        content=payload.message,
    )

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
        session_id=thread_id,
        user_id=str(current_user.id),
        role_id=current_user.role_id,
        role_name=contract.role_name,
        current_query=payload.message,
        retrieval_contract=contract,
    )
    state["stream"] = bool(payload.stream)

    result_state = flow.invoke(state)
    route = str(result_state.get("route", ""))
    if route == Route.CLARIFICATION_REQUIRED.value:
        clarification_prompt = str(
            result_state.get("clarification_prompt")
            or result_state.get("answer")
            or ""
        )
        response = ChatResponse(
            status="clarify",
            thread_id=str(result_state.get("session_id", thread_id)),
            answer=None,
            citations=[],
            retrieved_chunks=[],
            partial_success=False,
            abstain=False,
            clarify=True,
            clarification_prompt=clarification_prompt,
            abstain_reason=None,
            error=None,
        )
        _persist_message(
            db=db,
            current_user=current_user,
            thread_id=response.thread_id,
            role="assistant",
            content=clarification_prompt,
        )
        latency_ms = int((time.perf_counter() - started_at) * 1000)
        logger.info(
            "chat_audit",
            extra={
                "user_id": str(current_user.id),
                "original_message": payload.message,
                "rewritten_query": str(result_state.get("rewritten_query", "") or ""),
                "thread_id": response.thread_id,
                "status": response.status,
                "citation_ids": [],
                "latency_ms": latency_ms,
            },
        )
        return response

    citations = [
        ChatCitationResponse(
            citation_no=int(item.get("citation_no", 0) or 0),
            document_id=str(item.get("document_id", "")),
            chunk_id=str(item.get("chunk_id", "")),
            page_number=int(item.get("page_number", 0) or 0),
            source_title=str(item.get("source_title", "") or ""),
            snippet=str(item.get("chunk_text", "") or ""),
        )
        for item in result_state.get("citations", [])
    ]
    retrieved_chunks = [
        RetrievalChunkResponse.model_validate(item)
        for item in result_state.get("selected_chunks", [])
    ]
    raw_status = str(result_state.get("status", "error"))
    status = raw_status if raw_status in {"success", "abstain", "partial_success"} else "error"

    if payload.stream and status == "success" and result_state.get("stream_ready"):
        response_thread_id = str(result_state.get("session_id", thread_id))
        rewritten_query = str(result_state.get("rewritten_query", "") or "")
        return StreamingResponse(
            _stream_answer(
                should_persist=db is not None,
                current_user=current_user,
                thread_id=response_thread_id,
                prompt=str(result_state.get("stream_prompt", "") or ""),
                citations=citations,
                retrieved_chunks=retrieved_chunks,
                started_at=started_at,
                original_message=payload.message,
                rewritten_query=rewritten_query,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    error_payload = result_state.get("error")
    if status in {"abstain", "partial_success", "error"}:
        if isinstance(error_payload, dict):
            error = ChatError.model_validate(error_payload)
        else:
            error = ChatError(code="UNKNOWN_ERROR", message="Chat request failed.")
    else:
        error = None

    response = ChatResponse(
        status=status,  # type: ignore[arg-type]
        thread_id=str(result_state.get("session_id", thread_id)),
        answer=result_state.get("answer"),
        citations=citations,
        retrieved_chunks=retrieved_chunks,
        partial_success=bool(result_state.get("partial_success", False)),
        abstain=status == "abstain",
        clarify=False,
        abstain_reason=result_state.get("abstain_reason"),
        error=error,
    )
    _persist_message(
        db=db,
        current_user=current_user,
        thread_id=response.thread_id,
        role="assistant",
        content=response.answer or "",
    )
    latency_ms = int((time.perf_counter() - started_at) * 1000)
    logger.info(
        "chat_audit",
        extra={
            "user_id": str(current_user.id),
            "original_message": payload.message,
            "rewritten_query": str(result_state.get("rewritten_query", "") or ""),
            "thread_id": response.thread_id,
            "status": response.status,
            "citation_ids": [f"{item.document_id}:{item.chunk_id}" for item in response.citations],
            "latency_ms": latency_ms,
        },
    )
    return response
