from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import json
import unicodedata
from typing import Any, Literal, TypedDict
from uuid import UUID

from app.core.chatbot_contract import RetrievalContract
from app.core.config import get_settings
from app.helpers.text_normalize import normalize_for_sparse
from app.prompts import (
    CHATBOT_ANSWER_PROMPT,
    CHATBOT_CLARIFY_PROMPT,
    CHATBOT_CONTEXTUALIZE_PROMPT,
    CHATBOT_FALLBACK_PROMPT,
    CHATBOT_REWRITE_PROMPT,
    CHATBOT_ROUTER_PROMPT,
)


class NodeState(str, Enum):
    AUTH_CONTEXT_LOADER = "auth_context_loader"
    CONTEXTUALIZE_QUERY = "contextualize_query"
    INTENT_ROUTER = "intent_router"
    CLARIFY_QUERY = "clarify_query"
    RETRIEVAL = "retrieval"
    RERANK = "rerank"
    GRADE = "grade"
    REWRITE_QUERY = "rewrite_query"
    ANSWER = "answer"
    FALLBACK_ANSWER = "fallback_answer"
    SAVE_TURN = "save_turn"
    TOOL_USE = "tool_use"
    END = "end"


class Route(str, Enum):
    INFO_QUERY = "info_query"
    ACTION_QUERY = "action_query"
    CLARIFICATION_REQUIRED = "clarification_required"
    REWRITE_REQUIRED = "rewrite_required"
    FALLBACK = "fallback"


class QueryAction(str, Enum):
    CLARIFY = "clarify"
    REWRITE = "rewrite"
    RETRIEVE = "retrieve"
    FALLBACK = "fallback"


class RouterDecision(TypedDict, total=False):
    action: str
    confidence: float
    language: str
    reason: str


class Grade(str, Enum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


class MessageItem(TypedDict, total=False):
    role: Literal["user", "assistant", "system"]
    content: str
    created_at: str


class RetrievedDocumentItem(TypedDict, total=False):
    document_id: str
    chunk_id: str
    content: str
    page: int
    page_number: int
    score: float
    normalized_score: float
    rerank_score: float
    is_fallback: bool
    parent_id: str
    order: int
    effective_date: str
    is_active: bool
    role_allowed: list[str]


class CitationItem(TypedDict, total=False):
    citation_no: int
    document_id: str
    page_number: int
    chunk_text: str
    chunk_id: str
    source_title: str


class ChatState(TypedDict, total=False):
    session_id: str
    user_id: str
    role_id: str
    role_name: str
    messages: list[MessageItem]
    # Query layers (2.2): original_query is immutable after client send;
    # contextualized_query is the standalone rewrite used by router/retrieval/clarify;
    # rewritten_query is only written by the grade-retry rewrite node.
    original_query: str
    contextualized_query: str
    rewritten_query: str
    active_query: str
    current_query: str
    # History loaded before persisting user message (2.9)
    history_turns: list[dict]
    retrieved_docs: list[RetrievedDocumentItem]
    allowed_document_ids: list[str]
    selected_version_cluster: dict[str, Any]
    selected_chunks: list[RetrievedDocumentItem]
    clean_context: str
    resolution_reason: str
    retry_count: int
    route: str
    intent: str
    intent_confidence: float
    language: str
    needs_clarification: bool
    needs_rewrite: bool
    grade: str
    citations: list[CitationItem]
    answer: str
    status: str
    partial_success: bool
    abstain: bool
    abstain_reason: str
    clarification_prompt: str
    stream: bool
    stream_prompt: str
    stream_ready: bool
    node_state: str
    timestamp: str
    retrieval_contract: dict[str, Any]
    tool_name: str
    tool_input: dict[str, Any]
    tool_output: dict[str, Any]
    error: dict[str, Any]
    fallback_reason: str
    answer_metadata: dict[str, Any]


@dataclass(slots=True)
class LangGraphTransition:
    node: NodeState
    next_node: NodeState
    reason: str


@dataclass(slots=True)
class LangGraphPlan:
    """
    Step 2 implementation: state machine + node transition design.

    This module intentionally focuses on orchestration structure only.
    Retrieval, reranking, answer generation, and persistence are handled in
    later steps.
    """

    max_rewrite_retries: int = 3
    transitions: list[LangGraphTransition] = field(default_factory=list)

    def build_default_transitions(self) -> list[LangGraphTransition]:
        return [
            LangGraphTransition(
                node=NodeState.AUTH_CONTEXT_LOADER,
                next_node=NodeState.INTENT_ROUTER,
                reason="Load authenticated user context and retrieval contract first.",
            ),
            LangGraphTransition(
                node=NodeState.INTENT_ROUTER,
                next_node=NodeState.CLARIFY_QUERY,
                reason="Route ambiguous user questions to clarification before retrieval.",
            ),
            LangGraphTransition(
                node=NodeState.INTENT_ROUTER,
                next_node=NodeState.RETRIEVAL,
                reason="Route normal information-seeking queries to retrieval.",
            ),
            LangGraphTransition(
                node=NodeState.INTENT_ROUTER,
                next_node=NodeState.TOOL_USE,
                reason="Route action/system queries to tool execution.",
            ),
            LangGraphTransition(
                node=NodeState.CLARIFY_QUERY,
                next_node=NodeState.END,
                reason="Return clarification question to user and end turn.",
            ),
            LangGraphTransition(
                node=NodeState.RETRIEVAL,
                next_node=NodeState.RERANK,
                reason="Hybrid search must be followed by reranking.",
            ),
            LangGraphTransition(
                node=NodeState.RERANK,
                next_node=NodeState.GRADE,
                reason="Rerank output should be graded before answering.",
            ),
            LangGraphTransition(
                node=NodeState.GRADE,
                next_node=NodeState.ANSWER,
                reason="Adequate context can proceed to final answer.",
            ),
            LangGraphTransition(
                node=NodeState.GRADE,
                next_node=NodeState.REWRITE_QUERY,
                reason="Insufficient context should trigger query rewrite.",
            ),
            LangGraphTransition(
                node=NodeState.REWRITE_QUERY,
                next_node=NodeState.RETRIEVAL,
                reason="Rewrite query and try retrieval again.",
            ),
            LangGraphTransition(
                node=NodeState.REWRITE_QUERY,
                next_node=NodeState.FALLBACK_ANSWER,
                reason="Stop after retry budget is exhausted.",
            ),
            LangGraphTransition(
                node=NodeState.TOOL_USE,
                next_node=NodeState.ANSWER,
                reason="Tool execution can feed the final answer.",
            ),
            LangGraphTransition(
                node=NodeState.ANSWER,
                next_node=NodeState.SAVE_TURN,
                reason="Persist final answer and citations.",
            ),
            LangGraphTransition(
                node=NodeState.FALLBACK_ANSWER,
                next_node=NodeState.SAVE_TURN,
                reason="Persist fallback response and audit trail.",
            ),
            LangGraphTransition(
                node=NodeState.SAVE_TURN,
                next_node=NodeState.END,
                reason="Conversation turn is complete.",
            ),
        ]

    def build_state_template(
        self,
        *,
        session_id: str,
        user_id: str,
        role_id: str | None,
        role_name: str,
        current_query: str,
        retrieval_contract: RetrievalContract,
    ) -> ChatState:
        now_utc = datetime.now(timezone.utc).isoformat()
        return ChatState(
            session_id=session_id,
            user_id=user_id,
            role_id=role_id or "",
            role_name=role_name,
            messages=[],
            original_query=current_query,
            rewritten_query="",
            active_query=current_query,
            current_query=current_query,
            retrieved_docs=[],
            allowed_document_ids=[str(doc_id) for doc_id in retrieval_contract.allowed_document_ids],
            selected_version_cluster={},
            selected_chunks=[],
            clean_context="",
            resolution_reason="",
            retry_count=0,
            route=Route.INFO_QUERY.value,
            intent="info_query",
            intent_confidence=0.0,
            language="unknown",
            needs_clarification=False,
            needs_rewrite=False,
            grade=Grade.UNKNOWN.value,
            citations=[],
            answer="",
            status="initialized",
            node_state=NodeState.AUTH_CONTEXT_LOADER.value,
            timestamp=now_utc,
            retrieval_contract={
                "user_id": str(retrieval_contract.user_id),
                "role_id": str(retrieval_contract.role_id) if retrieval_contract.role_id else None,
                "role_name": retrieval_contract.role_name,
                "allowed_document_ids": [str(doc_id) for doc_id in retrieval_contract.allowed_document_ids],
                "now_utc": retrieval_contract.now_utc.isoformat(),
            },
        )


def init_chat_state(
    *,
    session_id: str,
    user_id: str,
    role_id: UUID | str | None,
    role_name: str,
    current_query: str,
    retrieval_contract: RetrievalContract,
) -> ChatState:
    plan = LangGraphPlan()
    return plan.build_state_template(
        session_id=session_id,
        user_id=str(user_id),
        role_id=str(role_id) if role_id else None,
        role_name=role_name,
        current_query=current_query,
        retrieval_contract=retrieval_contract,
    )


def _normalize_for_marker_match(text: str) -> str:
    return normalize_for_sparse(text).lower()


def _query_contains_marker_phrase(normalized: str, marker: str) -> bool:
    query_tokens = normalized.split()
    marker_tokens = marker.split()
    if not marker_tokens or len(marker_tokens) > len(query_tokens):
        return False
    window = len(marker_tokens)
    for index in range(len(query_tokens) - window + 1):
        if query_tokens[index : index + window] == marker_tokens:
            return True
    return False


def _query_matches_any_marker_phrase(normalized: str, markers: list[str]) -> bool:
    return any(_query_contains_marker_phrase(normalized, marker) for marker in markers)


def query_has_vietnamese_diacritics(text: str) -> bool:
    if "đ" in text.lower():
        return True
    decomposed = unicodedata.normalize("NFD", text)
    return any(unicodedata.category(char) == "Mn" for char in decomposed)


def matches_vi_noise_markers(text: str) -> bool:
    normalized = _normalize_for_marker_match(text)
    return any(marker in normalized for marker in VI_NOISE_MARKERS)


def resolve_retrieval_query(state: ChatState) -> str:
    return (
        str(state.get("rewritten_query") or "").strip()
        or str(state.get("contextualized_query") or "").strip()
        or str(state.get("active_query") or "").strip()
        or str(state.get("current_query") or "").strip()
    )


def resolve_grade_language(state: ChatState) -> tuple[str, str]:
    router_language = str(state.get("language") or "unknown").strip().lower()
    if router_language in {"vi", "en", "mixed"}:
        return router_language, "router"

    retrieval_query = resolve_retrieval_query(state)
    if query_has_vietnamese_diacritics(retrieval_query) or matches_vi_noise_markers(retrieval_query):
        return "vi", "heuristic"

    return "unknown", "default"


def resolve_confidence_threshold(*, language: str, is_fallback: bool) -> float:
    settings = get_settings()
    if is_fallback:
        return float(settings.CONFIDENCE_THRESHOLD_FALLBACK)
    if language == "vi":
        return float(settings.CONFIDENCE_THRESHOLD_VI)
    return float(settings.CONFIDENCE_THRESHOLD)


def resolve_grade_score(top_doc: dict[str, Any]) -> tuple[float, float, str, bool]:
    is_fallback = bool(top_doc.get("is_fallback", False))
    has_rerank_score = "rerank_score" in top_doc and top_doc.get("rerank_score") is not None

    if not is_fallback and not has_rerank_score:
        is_fallback = True

    if is_fallback:
        score = float(top_doc.get("normalized_score", top_doc.get("score", 0.0)) or 0.0)
        threshold = float(get_settings().CONFIDENCE_THRESHOLD_FALLBACK)
        return score, threshold, "normalized_score", True

    if has_rerank_score:
        score = float(top_doc.get("rerank_score", 0.0) or 0.0)
        return score, 0.0, "rerank_score", False

    score = float(top_doc.get("normalized_score", top_doc.get("score", 0.0)) or 0.0)
    return score, 0.0, "normalized_score", False


def _language_aware_rewrite_suffix(language: str) -> str:
    return VI_REWRITE_SUFFIX if language == "vi" else EN_REWRITE_SUFFIX


def grade_retry_rewrite(state: ChatState) -> ChatState:
    retry_count = int(state.get("retry_count", 0)) + 1
    state["retry_count"] = retry_count
    if retry_count > 3:
        state["node_state"] = NodeState.FALLBACK_ANSWER.value
        state["status"] = "rewrite_budget_exhausted"
        return state

    base_query = str(
        state.get("contextualized_query") or state.get("current_query", "") or ""
    ).strip()
    language, _ = resolve_grade_language(state)
    suffix = _language_aware_rewrite_suffix(language)
    rewritten_query = base_query

    try:
        from app.services.gemini_client import gemini_generate_content

        generated = gemini_generate_content(
            prompt=f"{CHATBOT_REWRITE_PROMPT}\n\nQuery: {base_query}",
            model=get_settings().GEMINI_GENERATE_MODEL,
            temperature=0.0,
            system_instruction="Return only the rewritten query text.",
        ).strip()
        if generated and generated != base_query:
            rewritten_query = generated
        else:
            rewritten_query = f"{base_query} {suffix}".strip()
    except Exception:
        rewritten_query = f"{base_query} {suffix}".strip()

    state["rewritten_query"] = rewritten_query
    state["active_query"] = rewritten_query
    state["status"] = "query_rewritten"
    state["node_state"] = NodeState.RETRIEVAL.value
    return state


# Vietnamese typo/noise markers for contextualize-skip heuristic only.
# Purpose: detect VI queries that need LLM cleaning on a new thread (same role as
# English entries in REWRITE_MARKERS). MUST NOT be merged with VI_AMBIGUOUS_MARKERS.
VI_NOISE_MARKERS: list[str] = [
    "chinh sach",
    "nghi phep",
    "bao hiem",
    "hop dong",
    "quy dinh",
    "nhan vien",
    "luong",
    "phep",
]

# Shared constant: typo/noise markers used by BOTH the contextualize skip check
# and the router fallback. English typos plus VI_NOISE_MARKERS (contextualize-skip only).
REWRITE_MARKERS: list[str] = [
    "plz",
    "pls",
    "policyy",
    "comapny",
    "polciy",
    "contsact",
    "explane",
    "relevent",
    *VI_NOISE_MARKERS,
]

# Vietnamese ambiguity markers for fallback router clarify routing only.
# Purpose: detect fragments lacking standalone meaning on a new thread.
# MUST NOT be conflated with VI_NOISE_MARKERS / REWRITE_MARKERS.
VI_AMBIGUOUS_MARKERS: list[str] = [
    "cai nay",
    "cai kia",
    "the con",
    "con cai",
    "cai do",
]

VI_REWRITE_SUFFIX = "chính sách hiện hành"
EN_REWRITE_SUFFIX = "relevant policy current version"


def contextualize_query_node(state: ChatState) -> ChatState:
    """
    Rewrite the user query into a standalone question using conversation history
    and clean any typos/noise (2.1). Placed before intent_router so the router
    and all downstream nodes always receive a self-contained, clean query.

    Skip conditions (2.5):
    - history is empty AND the query contains no noise markers from REWRITE_MARKERS.
    On skip, contextualized_query is set to original_query verbatim.

    Degrade path (2.10): on LLM timeout or error, set contextualized_query =
    original_query, flag answer_metadata["contextualize_degraded"] = True, log
    at WARNING level, and continue — MUST NOT raise HTTP 503.
    """
    import logging
    import threading
    import time

    logger = logging.getLogger(__name__)

    original_query = (state.get("original_query") or state.get("current_query") or "").strip()
    history_turns: list[dict] = state.get("history_turns") or []

    # 2.5 — skip when history is empty AND no noise markers detected
    normalized_query = _normalize_for_marker_match(original_query)
    has_noise = any(marker in normalized_query for marker in REWRITE_MARKERS)
    if not history_turns and not has_noise:
        state["contextualized_query"] = original_query
        state["active_query"] = original_query
        state["answer_metadata"] = {
            **(state.get("answer_metadata", {}) or {}),
            "contextualize_latency_ms": 0,
        }
        state["status"] = "contextualize_skipped"
        return state

    # Build history block for prompt
    history_lines: list[str] = []
    for turn in history_turns:
        role = turn.get("role", "user")
        content = turn.get("content", "").strip()
        if content:
            history_lines.append(f"{role}: {content}")
    history_text = "\n".join(history_lines) if history_lines else "(none)"

    prompt = CHATBOT_CONTEXTUALIZE_PROMPT.format(history=history_text, query=original_query)
    settings = get_settings()
    timeout_s = (settings.CONTEXTUALIZE_TIMEOUT_MS or 5000) / 1000.0

    contextualized: str | None = None
    error_occurred = False

    def _call() -> None:
        nonlocal contextualized
        try:
            from app.services.gemini_client import gemini_generate_content

            result = gemini_generate_content(
                prompt=prompt,
                model=settings.GEMINI_GENERATE_MODEL,
                temperature=0.0,
                system_instruction="Return only the rewritten standalone query.",
            ).strip()
            if result:
                contextualized = result
        except Exception:
            pass  # handled below via contextualized is None

    thread = threading.Thread(target=_call, daemon=True)
    call_started = time.perf_counter()
    thread.start()
    thread.join(timeout=timeout_s)
    contextualize_latency_ms = int((time.perf_counter() - call_started) * 1000)

    if contextualized is None:
        # 2.10 — degrade path: LLM timed out or errored
        error_occurred = True
        logger.warning(
            "contextualize_query degrade: LLM did not return in %.1fs — using original_query",
            timeout_s,
        )
        contextualized = original_query

    state["contextualized_query"] = contextualized
    state["active_query"] = contextualized
    state["answer_metadata"] = {
        **(state.get("answer_metadata", {}) or {}),
        "contextualize_degraded": error_occurred,
        "contextualize_latency_ms": contextualize_latency_ms,
    }
    state["status"] = "query_contextualized"
    return state


def router_node(state: ChatState) -> ChatState:
    """
    LLM-assisted router. Consumes contextualized_query (2.1) — the standalone
    rewrite produced by contextualize_query_node — so the router never sees
    raw follow-up fragments. REWRITE action is no longer emitted; noisy queries
    are cleaned by contextualize before reaching here (2.1b).
    """
    # 2.1 — router MUST consume contextualized_query, not raw current_query
    query = (
        state.get("contextualized_query")
        or state.get("active_query")
        or state.get("current_query")
        or ""
    ).strip()
    if not query:
        state["route"] = Route.FALLBACK.value
        state["intent"] = Route.FALLBACK.value
        state["needs_clarification"] = False
        state["needs_rewrite"] = False
        state["intent_confidence"] = 0.0
        state["language"] = "unknown"
        state["status"] = "empty_query"
        state["node_state"] = NodeState.FALLBACK_ANSWER.value
        return state

    decision = _classify_query_with_llm(query, history_turns=state.get("history_turns") or [])
    action = str(decision.get("action", QueryAction.RETRIEVE.value) or QueryAction.RETRIEVE.value)
    confidence = float(decision.get("confidence", 0.0) or 0.0)
    language = str(decision.get("language", "unknown") or "unknown")
    reason = str(decision.get("reason", "") or "")

    state["language"] = language
    state["intent_confidence"] = confidence
    state["answer_metadata"] = {**(state.get("answer_metadata", {}) or {}), "router_reason": reason}

    # 2.1b — REWRITE is deprecated at this router; map it to RETRIEVAL since
    # contextualize_query_node already cleaned typos. Only CLARIFY / RETRIEVAL /
    # FALLBACK are valid edges out of intent_router.
    if action == QueryAction.CLARIFY.value:
        state["route"] = Route.CLARIFICATION_REQUIRED.value
        state["intent"] = Route.CLARIFICATION_REQUIRED.value
        state["needs_clarification"] = True
        state["needs_rewrite"] = False
        state["status"] = "needs_clarification"
        state["node_state"] = NodeState.CLARIFY_QUERY.value
    elif action == QueryAction.FALLBACK.value or confidence < 0.2:
        state["route"] = Route.FALLBACK.value
        state["intent"] = Route.FALLBACK.value
        state["needs_clarification"] = False
        state["needs_rewrite"] = False
        state["status"] = "router_fallback"
        state["node_state"] = NodeState.FALLBACK_ANSWER.value
    else:
        # RETRIEVE and the deprecated REWRITE both go to retrieval
        state["route"] = Route.INFO_QUERY.value
        state["intent"] = Route.INFO_QUERY.value
        state["needs_clarification"] = False
        state["needs_rewrite"] = False
        state["status"] = "info_routed"
        state["node_state"] = NodeState.RETRIEVAL.value

    return state


def clarify_query_node(state: ChatState) -> ChatState:
    """
    Prepare a clarification question instead of retrieving too early.
    """
    # 2.2 — clarify node reads contextualized_query (standalone rewrite)
    query = (
        state.get("contextualized_query")
        or state.get("active_query")
        or state.get("current_query")
        or ""
    ).strip()
    clarification_question = "Can you clarify which document, topic, or timeframe you mean?"
    try:
        from app.services.gemini_client import gemini_generate_content

        generated = gemini_generate_content(
            prompt=f"{CHATBOT_CLARIFY_PROMPT}\n\nUser query: {query}",
            model=get_settings().GEMINI_GENERATE_MODEL,
            temperature=0.0,
            system_instruction="Return only one short clarification question.",
        ).strip()
        if generated:
            clarification_question = generated
    except Exception:
        pass

    state["status"] = "clarification_generated"
    state["node_state"] = NodeState.END.value
    state["answer"] = clarification_question
    return state



def _classify_query_with_llm(query: str, *, history_turns: list | None = None) -> RouterDecision:
    try:
        from app.services.gemini_client import gemini_generate_content, GeminiError
        prompt = f"{CHATBOT_ROUTER_PROMPT}\n\nQuery: {query}"
        raw_text = gemini_generate_content(
            prompt=prompt,
            temperature=0.0,
            system_instruction="Return only strict JSON.",
        )
        raw_text = raw_text.strip()
        if raw_text.startswith("```"):
            raw_text = raw_text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        data = json.loads(raw_text or "{}")
        if not isinstance(data, dict):
            return _classify_query_fallback(query, history_turns=history_turns)
        return {
            "action": str(data.get("action", QueryAction.RETRIEVE.value)),
            "confidence": float(data.get("confidence", 0.0) or 0.0),
            "language": str(data.get("language", "unknown") or "unknown"),
            "reason": str(data.get("reason", "") or ""),
        }
    except Exception:
        return _classify_query_fallback(query, history_turns=history_turns)



def _classify_query_fallback(query: str, *, history_turns: list | None = None) -> RouterDecision:
    normalized = _normalize_for_marker_match(query)
    token_count = len(normalized.split())
    ambiguous_markers = ["help", "unclear", "not sure", "please clarify", "what do you mean", "huh", "this", "that", "it"]
    action_markers = ["create", "update", "delete", "export", "send", "approve", "generate report", "schedule", "trigger"]

    if not normalized:
        return {"action": QueryAction.FALLBACK.value, "confidence": 0.0, "language": "unknown", "reason": "empty_query"}
    if not history_turns and _query_matches_any_marker_phrase(normalized, VI_AMBIGUOUS_MARKERS):
        return {"action": QueryAction.CLARIFY.value, "confidence": 0.6, "language": "unknown", "reason": "ambiguous_vi_query"}
    if len(normalized) < 4 or normalized in {"it", "this", "that"} or any(marker in normalized for marker in ambiguous_markers):
        return {"action": QueryAction.CLARIFY.value, "confidence": 0.6, "language": "unknown", "reason": "ambiguous_query"}
    if any(marker in normalized for marker in action_markers):
        return {"action": QueryAction.FALLBACK.value, "confidence": 0.4, "language": "unknown", "reason": "action_query_not_supported"}
    if token_count >= 2 and any(marker in normalized for marker in REWRITE_MARKERS):
        return {"action": QueryAction.REWRITE.value, "confidence": 0.8, "language": "unknown", "reason": "noisy_query"}
    return {"action": QueryAction.RETRIEVE.value, "confidence": 0.7, "language": "unknown", "reason": "ready_for_retrieval"}


def retrieval_node(state: ChatState) -> ChatState:
    """
    Retrieval node placeholder.

    Step 2 only defines orchestration. Real retrieval will be implemented in
    the next step using the retrieval contract and Qdrant filters.
    """
    state["status"] = "retrieval_pending"
    state["node_state"] = NodeState.RERANK.value
    return state


def rerank_node(state: ChatState) -> ChatState:
    state["status"] = "rerank_pending"
    state["node_state"] = NodeState.GRADE.value
    return state


def grade_documents_node(state: ChatState) -> ChatState:
    state["status"] = "grading_pending"
    state["grade"] = Grade.UNKNOWN.value
    state["node_state"] = NodeState.REWRITE_QUERY.value
    return state


def rewrite_query_node(state: ChatState) -> ChatState:
    """
    Deprecated legacy stub — delegates to grade_retry_rewrite so behavior matches
    ChatbotFlowBuilder._rewrite (canonical path per ADR-0012 / design D4).
    """
    return grade_retry_rewrite(state)


def tool_use_node(state: ChatState) -> ChatState:
    state["status"] = "tool_execution_pending"
    state["node_state"] = NodeState.ANSWER.value
    return state


def answer_node(state: ChatState) -> ChatState:
    state["status"] = "answer_pending"
    state["node_state"] = NodeState.END.value
    return state


def fallback_answer_node(state: ChatState) -> ChatState:
    state["status"] = "fallback_pending"
    state["node_state"] = NodeState.END.value
    return state


def save_to_db_node(state: ChatState) -> ChatState:
    state["status"] = "persist_pending"
    state["node_state"] = NodeState.END.value
    return state
