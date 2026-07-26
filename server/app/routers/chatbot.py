from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.chatbot_contract import ChatbotContractService
from app.core.chatbot_flow import ANSWER_SYSTEM_INSTRUCTION, ChatGraphDeps, ChatbotFlowBuilder
from app.core.config import get_settings
from app.core.dependencies import get_current_user, get_qdrant_service
from app.core.langgraph_flow import Route, init_chat_state
from app.core.retrieval import RetrievalService
from app.core.thread_view import render_message, resolve_active_document_ids
from app.db.database import SessionLocal, get_db
from app.model.message import Message
from app.model.message_citation import MessageCitation
from app.model.thread import Thread
from app.model.user import User
from app.schemas.retrieval import (
    ChatCitationResponse,
    ChatError,
    ChatRequest,
    ChatResponse,
    RetrievalChunkResponse,
)
from app.schemas.thread import ThreadDetailResponse, ThreadListItem, ThreadListResponse
from app.services.embedding_factory import build_embedding_service
from app.services.embedding_service import EmbeddingService
from app.services.gemini_client import GeminiError, GeminiQuotaError, gemini_stream_generate_content
from app.services.qdrant_service import QdrantService

router = APIRouter(prefix="/chatbot", tags=["chatbot"])
logger = logging.getLogger(__name__)

_QUOTA_MARKERS = ("429", "resource_exhausted", "quota", "rate-limit", "rate_limit", "rate limit")

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

# LangGraph node name → client-facing phase id (auth_context_loader / answer omitted).
_GRAPH_NODE_PHASE: dict[str, str] = {
    "contextualize_query": "contextualize",
    "intent_router": "route",
    "clarify_query": "clarify",
    "retrieval": "retrieve",
    "rerank": "rerank",
    "grade": "grade",
    "rewrite_query": "rewrite",
    "fallback_answer": "fallback",
}


def _classify_stream_error(exc: BaseException) -> tuple[str, str]:
    """Map stream exceptions to normative SSE error.code values (rag-chat / D7)."""
    import requests

    if isinstance(exc, GeminiQuotaError):
        return (
            "LLM_QUOTA_EXHAUSTED",
            "AI quota or rate limit exhausted during answer generation.",
        )
    if isinstance(exc, (TimeoutError, requests.exceptions.Timeout)):
        return (
            "LLM_STREAM_TIMEOUT",
            "Answer generation timed out during streaming.",
        )
    if isinstance(exc, GeminiError):
        lowered = str(exc).lower()
        if any(marker in lowered for marker in _QUOTA_MARKERS):
            return (
                "LLM_QUOTA_EXHAUSTED",
                "AI quota or rate limit exhausted during answer generation.",
            )
    return (
        "LLM_GENERATION_FAILED",
        "Answer generation failed during streaming.",
    )


def _build_embedding_service() -> EmbeddingService:
    from app.services.gemini_client import is_gemini_api_key_configured

    if not is_gemini_api_key_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GEMINI_API_KEY is required for the chatbot embedding service",
        )
    return build_embedding_service()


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


def _load_history_turns(
    *,
    db: Session,
    thread_id: str,
    current_user: User,
    max_turns: int,
) -> list[dict]:
    """Load last N turns (user+assistant pairs) for contextualize, excluding clarify-only assistant turns.

    Must be called BEFORE persisting the current user message so the current
    turn is not included in the history passed to contextualize.
    """
    try:
        thread_uuid = UUID(thread_id)
    except ValueError:
        return []

    # Load recent messages ordered oldest-first for pairing; fetch more than needed
    # to account for clarify turns that will be filtered out.
    messages = (
        db.query(Message)
        .options(joinedload(Message.citations))
        .filter(Message.thread_id == thread_uuid)
        .order_by(Message.created_at.desc())
        .limit(max_turns * 4)
        .all()
    )
    messages = list(reversed(messages))

    turns: list[dict] = []
    i = 0
    while i < len(messages) and len(turns) < max_turns:
        msg = messages[i]
        if msg.role == "user":
            # Look for the immediately following assistant message
            assistant_msg = messages[i + 1] if i + 1 < len(messages) and messages[i + 1].role == "assistant" else None

            # 3.5 — skip clarify-only assistant turns (no real citations, clarify status)
            if assistant_msg is not None:
                is_clarify = (
                    not assistant_msg.citations  # empty citations
                    # Status stored in content is not reliable here; use citation emptiness
                    # as the primary signal per design D10
                )
                if is_clarify:
                    i += 2
                    continue

            user_content = msg.content[:500]
            turn: dict = {"role": "user", "content": user_content}
            turns.append(turn)

            if assistant_msg is not None:
                turns.append({"role": "assistant", "content": assistant_msg.content[:800]})
                i += 2
            else:
                i += 1
        else:
            i += 1

    return turns


def _persist_message(
    *,
    db: Session | None,
    current_user: User,
    thread_id: str,
    role: str,
    content: str,
    is_new_thread: bool = False,
    first_user_message: str | None = None,
) -> tuple[str, str] | None:
    """Persist a message row and return (thread_id, message_id).

    Uses db.flush() — NOT db.commit(). The caller is responsible for committing
    so citations can be written in the same transaction as the assistant message.

    For user messages on a new thread, pass is_new_thread=True and
    first_user_message to auto-generate threads.title.
    """
    if db is None:
        return None
    try:
        thread_uuid = UUID(thread_id)
    except ValueError:
        return None

    thread = (
        db.query(Thread)
        .filter(Thread.id == thread_uuid, Thread.user_id == current_user.id)
        .one_or_none()
    )
    if thread is None:
        title: str | None = None
        if is_new_thread and first_user_message:
            title = first_user_message[:50]
        thread = Thread(id=thread_uuid, user_id=current_user.id, title=title)
        db.add(thread)
        db.flush()

    # 3.3 — explicit updated_at so sidebar sort reflects new activity
    thread.updated_at = func.now()

    message = Message(thread_id=thread.id, role=role, content=content)
    db.add(message)
    db.flush()

    return str(thread.id), str(message.id)


def _persist_citations(
    *,
    db: Session,
    message_id: str,
    citations: list[dict],
) -> None:
    """Insert citation snapshots for an assistant message in the caller's transaction.

    Idempotent (4.4): existing citations for the message are deleted first so a
    re-persist of the same (thread_id, message_id) replaces rather than duplicates.
    Does NOT commit — the caller commits message + citations atomically (D7).
    """
    try:
        message_uuid = UUID(message_id)
    except ValueError:
        return

    db.query(MessageCitation).filter(MessageCitation.message_id == message_uuid).delete(
        synchronize_session=False
    )

    for item in citations:
        document_id = str(item.get("document_id", "") or "").strip()
        if not document_id:
            continue
        try:
            document_uuid = UUID(document_id)
        except ValueError:
            continue
        db.add(
            MessageCitation(
                message_id=message_uuid,
                document_id=document_uuid,
                document_version_id=item.get("document_version_id") or None,
                chunk_id=str(item.get("chunk_id", "") or ""),
                block_id=item.get("block_id") or None,
                citation_no=int(item.get("citation_no", 0) or 0),
                page_number=int(item["page_number"]) if item.get("page_number") is not None else None,
                source_title=item.get("source_title") or None,
                snippet=item.get("chunk_text") if item.get("chunk_text") is not None else item.get("snippet"),
            )
        )


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _citations_from_state(result_state: dict) -> list[ChatCitationResponse]:
    return [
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


def _retrieved_chunks_from_state(result_state: dict) -> list[RetrievalChunkResponse]:
    return [
        RetrievalChunkResponse.model_validate(item)
        for item in result_state.get("selected_chunks", [])
    ]


def _normalized_status(result_state: dict) -> str:
    raw_status = str(result_state.get("status", "error"))
    return raw_status if raw_status in {"success", "abstain", "partial_success"} else "error"


def _error_from_state(result_state: dict, status_val: str) -> ChatError | None:
    if status_val not in {"abstain", "partial_success", "error"}:
        return None
    error_payload = result_state.get("error")
    if isinstance(error_payload, dict):
        return ChatError.model_validate(error_payload)
    return ChatError(code="UNKNOWN_ERROR", message="Chat request failed.")


def _log_chat_audit(
    *,
    current_user: User,
    original_message: str,
    result_state: dict,
    thread_id: str,
    status: str,
    citations: list[ChatCitationResponse],
    started_at: float,
) -> None:
    stream_meta = result_state.get("answer_metadata") or {}
    latency_ms = int((time.perf_counter() - started_at) * 1000)
    logger.info(
        "chat_audit",
        extra={
            "user_id": str(current_user.id),
            "original_message": original_message,
            "contextualized_query": str(result_state.get("contextualized_query", "") or ""),
            "rewritten_query": str(result_state.get("rewritten_query", "") or ""),
            "contextualize_degraded": bool(stream_meta.get("contextualize_degraded", False)),
            "contextualize_latency_ms": int(stream_meta.get("contextualize_latency_ms", 0) or 0),
            "thread_id": thread_id,
            "status": status,
            "citation_ids": [f"{item.document_id}:{item.chunk_id}" for item in citations],
            "latency_ms": latency_ms,
        },
    )


def _stream_answer(
    *,
    should_persist: bool,
    current_user: User,
    thread_id: str,
    prompt: str,
    citations: list[ChatCitationResponse],
    citation_records: list[dict],
    retrieved_chunks: list[RetrievalChunkResponse],
    started_at: float,
    original_message: str,
    rewritten_query: str,
    contextualized_query: str,
    contextualize_degraded: bool,
    contextualize_latency_ms: int,
    include_metadata: bool = True,
    emit_generate_phase: bool = True,
) -> Iterator[str]:
    if include_metadata:
        yield _sse_event(
            "metadata",
            {
                "thread_id": thread_id,
                "citations": [item.model_dump() for item in citations],
                "retrieved_chunks": [item.model_dump() for item in retrieved_chunks],
            },
        )

    if emit_generate_phase:
        yield _sse_event("phase", {"phase": "generate"})

    parts: list[str] = []
    stream_failed = False
    try:
        for delta in gemini_stream_generate_content(
            prompt=prompt,
            model=get_settings().GEMINI_CHAT_MODEL,
            temperature=0.2,
            system_instruction=ANSWER_SYSTEM_INSTRUCTION,
            timeout=get_settings().STREAM_TIMEOUT_SECONDS,
        ):
            parts.append(delta)
            yield _sse_event("token", {"delta": delta})
    except Exception as exc:  # noqa: BLE001 - surface any stream failure as partial_success
        stream_failed = True
        error_code, error_message = _classify_stream_error(exc)
        yield _sse_event(
            "error",
            {
                "status": "partial_success",
                "partial_success": True,
                "error": {
                    "code": error_code,
                    "message": error_message,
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
            result = _persist_message(
                db=stream_db,
                current_user=current_user,
                thread_id=thread_id,
                role="assistant",
                content=answer_text,
            )
            if result is not None:
                # Stream path is only entered on retrieval success, so citations are
                # always persisted (4.3) — partial_success (mid-stream LLM failure)
                # keeps the retrieved citations alongside partial content.
                _persist_citations(
                    db=stream_db,
                    message_id=result[1],
                    citations=citation_records,
                )
                stream_db.commit()
        except Exception:  # noqa: BLE001
            stream_db.rollback()
            raise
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
    _log_chat_audit(
        current_user=current_user,
        original_message=original_message,
        result_state={
            "contextualized_query": contextualized_query,
            "rewritten_query": rewritten_query,
            "answer_metadata": {
                "contextualize_degraded": contextualize_degraded,
                "contextualize_latency_ms": contextualize_latency_ms,
            },
        },
        thread_id=thread_id,
        status=final_status,
        citations=citations,
        started_at=started_at,
    )


def _stream_ask(
    *,
    payload: ChatRequest,
    current_user: User,
    thread_id: str,
    history_turns: list[dict],
    qdrant_service: QdrantService,
    started_at: float,
    has_db: bool,
) -> Iterator[str]:
    stream_db = SessionLocal() if has_db else None
    try:
        retrieval_service = _build_retrieval_service(stream_db, qdrant_service)
        flow = ChatbotFlowBuilder(
            ChatGraphDeps(
                retrieval_service=retrieval_service,
                user_resolver=lambda _state: current_user,
                answer_builder=None,
            )
        ).build()

        contract = ChatbotContractService.resolve_retrieval_contract(stream_db, current_user)
        state = init_chat_state(
            session_id=thread_id,
            user_id=str(current_user.id),
            role_id=current_user.role_id,
            role_name=contract.role_name,
            current_query=payload.message,
            retrieval_contract=contract,
        )
        state["stream"] = True
        state["history_turns"] = history_turns

        # Flush SSE connection before the graph runs (proxy/TTFB).
        yield _sse_event("phase", {"phase": "contextualize"})

        accumulated = dict(state)
        for chunk in flow.stream(state, stream_mode="updates"):
            for node_name, node_update in chunk.items():
                phase = _GRAPH_NODE_PHASE.get(node_name)
                if phase:
                    yield _sse_event("phase", {"phase": phase})
                if isinstance(node_update, dict):
                    accumulated = {**accumulated, **node_update}
        result_state = accumulated

        response_thread_id = str(result_state.get("session_id", thread_id))
        route = str(result_state.get("route", ""))

        if route == Route.CLARIFICATION_REQUIRED.value:
            clarification_prompt = str(
                result_state.get("clarification_prompt")
                or result_state.get("answer")
                or ""
            )
            if stream_db is not None:
                _persist_message(
                    db=stream_db,
                    current_user=current_user,
                    thread_id=response_thread_id,
                    role="assistant",
                    content=clarification_prompt,
                )
                stream_db.commit()
            yield _sse_event(
                "done",
                {
                    "status": "clarify",
                    "thread_id": response_thread_id,
                    "answer": None,
                    "partial_success": False,
                    "clarification_prompt": clarification_prompt,
                    "abstain_reason": None,
                    "error": None,
                },
            )
            _log_chat_audit(
                current_user=current_user,
                original_message=payload.message,
                result_state=result_state,
                thread_id=response_thread_id,
                status="clarify",
                citations=[],
                started_at=started_at,
            )
            return

        citations = _citations_from_state(result_state)
        retrieved_chunks = _retrieved_chunks_from_state(result_state)
        status_val = _normalized_status(result_state)

        if status_val == "success" and result_state.get("stream_ready"):
            stream_meta = result_state.get("answer_metadata") or {}
            yield from _stream_answer(
                should_persist=stream_db is not None,
                current_user=current_user,
                thread_id=response_thread_id,
                prompt=str(result_state.get("stream_prompt", "") or ""),
                citations=citations,
                citation_records=list(result_state.get("citations", [])),
                retrieved_chunks=retrieved_chunks,
                started_at=started_at,
                original_message=payload.message,
                rewritten_query=str(result_state.get("rewritten_query", "") or ""),
                contextualized_query=str(result_state.get("contextualized_query", "") or ""),
                contextualize_degraded=bool(stream_meta.get("contextualize_degraded", False)),
                contextualize_latency_ms=int(stream_meta.get("contextualize_latency_ms", 0) or 0),
                include_metadata=True,
                emit_generate_phase=True,
            )
            return

        error = _error_from_state(result_state, status_val)
        answer_text = str(result_state.get("answer") or "")
        if stream_db is not None:
            persist_result = _persist_message(
                db=stream_db,
                current_user=current_user,
                thread_id=response_thread_id,
                role="assistant",
                content=answer_text,
            )
            if persist_result is not None and status_val in {"success", "partial_success"}:
                _persist_citations(
                    db=stream_db,
                    message_id=persist_result[1],
                    citations=list(result_state.get("citations", [])),
                )
            stream_db.commit()

        done_payload: dict = {
            "status": status_val,
            "thread_id": response_thread_id,
            "answer": result_state.get("answer"),
            "partial_success": bool(result_state.get("partial_success", False)),
            "clarification_prompt": None,
            "abstain_reason": result_state.get("abstain_reason"),
            "error": error.model_dump() if error is not None else None,
        }
        yield _sse_event("done", done_payload)
        _log_chat_audit(
            current_user=current_user,
            original_message=payload.message,
            result_state=result_state,
            thread_id=response_thread_id,
            status=status_val,
            citations=citations,
            started_at=started_at,
        )
    finally:
        if stream_db is not None:
            stream_db.close()


@router.post("/ask", response_model=ChatResponse)
def ask_chatbot(
    payload: ChatRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    qdrant_service: QdrantService = Depends(get_qdrant_service),
):
    started_at = time.perf_counter()
    settings = get_settings()
    is_new_thread = not bool(payload.thread_id)
    thread_id = _resolve_thread_id(
        db=db,
        current_user=current_user,
        requested_thread_id=payload.thread_id,
    )

    # 3.1 — load history BEFORE persisting user message to exclude current turn
    history_turns: list[dict] = []
    if db is not None and not is_new_thread:
        history_turns = _load_history_turns(
            db=db,
            thread_id=thread_id,
            current_user=current_user,
            max_turns=settings.CONVERSATION_HISTORY_TURNS,
        )

    # Persist user message (flush only — commit happens after assistant message + citations)
    _persist_message(
        db=db,
        current_user=current_user,
        thread_id=thread_id,
        role="user",
        content=payload.message,
        is_new_thread=is_new_thread,
        first_user_message=payload.message if is_new_thread else None,
    )
    if db is not None:
        db.commit()

    if payload.stream:
        return StreamingResponse(
            _stream_ask(
                payload=payload,
                current_user=current_user,
                thread_id=thread_id,
                history_turns=history_turns,
                qdrant_service=qdrant_service,
                started_at=started_at,
                has_db=db is not None,
            ),
            media_type="text/event-stream",
            headers=_SSE_HEADERS,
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
    state["history_turns"] = history_turns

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
        if db is not None:
            db.commit()
        _log_chat_audit(
            current_user=current_user,
            original_message=payload.message,
            result_state=result_state,
            thread_id=response.thread_id,
            status=response.status,
            citations=[],
            started_at=started_at,
        )
        return response

    citations = _citations_from_state(result_state)
    retrieved_chunks = _retrieved_chunks_from_state(result_state)
    status_val = _normalized_status(result_state)
    error = _error_from_state(result_state, status_val)

    response = ChatResponse(
        status=status_val,  # type: ignore[arg-type]
        thread_id=str(result_state.get("session_id", thread_id)),
        answer=result_state.get("answer"),
        citations=citations,
        retrieved_chunks=retrieved_chunks,
        partial_success=bool(result_state.get("partial_success", False)),
        abstain=status_val == "abstain",
        clarify=False,
        abstain_reason=result_state.get("abstain_reason"),
        error=error,
    )
    persist_result = _persist_message(
        db=db,
        current_user=current_user,
        thread_id=response.thread_id,
        role="assistant",
        content=response.answer or "",
    )
    if db is not None:
        # 4.2 — persist rule keyed on retrieval success, not answer text:
        # success/partial_success carry retrieved citations; abstain/clarify do not.
        if persist_result is not None and status_val in {"success", "partial_success"}:
            _persist_citations(
                db=db,
                message_id=persist_result[1],
                citations=list(result_state.get("citations", [])),
            )
        db.commit()
    _log_chat_audit(
        current_user=current_user,
        original_message=payload.message,
        result_state=result_state,
        thread_id=response.thread_id,
        status=response.status,
        citations=response.citations,
        started_at=started_at,
    )
    return response


@router.get("/threads", response_model=ThreadListResponse)
def list_threads(
    limit: int = 20,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """§7.1 — list the current user's threads, newest first."""
    total = db.query(Thread).filter(Thread.user_id == current_user.id).count()
    threads = (
        db.query(Thread)
        .filter(Thread.user_id == current_user.id)
        .order_by(Thread.updated_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return ThreadListResponse(
        threads=[
            ThreadListItem(id=str(t.id), title=t.title, updated_at=t.updated_at)
            for t in threads
        ],
        total=total,
    )


@router.get("/threads/{thread_id}", response_model=ThreadDetailResponse)
def get_thread(
    thread_id: str,
    before: str | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """§7.2 — full thread with messages, orphan redaction (§5), and permission
    masking (§6).  Cursor pagination via ?before=<message_id>&limit=<n>.
    """
    try:
        thread_uuid = UUID(thread_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")

    thread = (
        db.query(Thread)
        .filter(Thread.id == thread_uuid, Thread.user_id == current_user.id)
        .one_or_none()
    )
    if thread is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found.")

    # Cursor pagination: fetch limit+1 to detect has_more
    msg_query = (
        db.query(Message)
        .filter(Message.thread_id == thread_uuid)
        .order_by(Message.created_at.asc())
    )
    if before:
        try:
            before_uuid = UUID(before)
            anchor = db.query(Message).filter(Message.id == before_uuid).one_or_none()
            if anchor is not None:
                msg_query = msg_query.filter(Message.created_at < anchor.created_at)
        except ValueError:
            pass

    messages = msg_query.limit(limit + 1).all()
    has_more = len(messages) > limit
    if has_more:
        messages = messages[:limit]

    next_cursor = str(messages[0].id) if has_more and messages else None

    # §6.2 — resolve contract ONCE; dedupe non-orphaned document_ids across the thread
    all_document_ids: set[UUID] = set()
    for msg in messages:
        for c in msg.citations:
            all_document_ids.add(c.document_id)

    active_document_ids = resolve_active_document_ids(db, all_document_ids)

    # §6.1 — full contract (membership + role + lifecycle)
    contract = ChatbotContractService.resolve_retrieval_contract(db, current_user)
    allowed_document_ids = contract.allowed_document_ids

    rendered_messages = [
        render_message(msg, active_document_ids, allowed_document_ids)
        for msg in messages
    ]

    return ThreadDetailResponse(
        id=str(thread.id),
        title=thread.title,
        created_at=thread.created_at,
        updated_at=thread.updated_at,
        messages=rendered_messages,
        has_more=has_more,
        next_cursor=next_cursor,
    )

