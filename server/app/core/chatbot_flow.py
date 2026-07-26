from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph

from app.core.config import get_settings
from app.core.langgraph_flow import (
    ChatState,
    NodeState,
    clarify_query_node,
    contextualize_query_node,
    grade_retry_rewrite,
    resolve_confidence_threshold,
    resolve_grade_language,
    resolve_grade_score,
    resolve_retrieval_query,
    router_node,
)
from app.prompts import CHATBOT_ANSWER_PROMPT
from app.core.retrieval import RetrievalResult, RetrievalService
from app.model.user import User
from app.services.gemini_client import gemini_count_tokens, gemini_generate_content


ANSWER_SYSTEM_INSTRUCTION = "You are a helpful assistant. Return only the final answer text."


@dataclass(slots=True)
class ChatGraphDeps:
    retrieval_service: RetrievalService
    user_resolver: Callable[[ChatState], User]
    answer_builder: Callable[[ChatState, RetrievalResult | None], ChatState] | None = None


class ChatbotFlowBuilder:
    """
    Real LangGraph runtime builder for the chatbot.
    """

    def __init__(self, deps: ChatGraphDeps):
        self.deps = deps

    def build(self):
        graph_builder = StateGraph(ChatState)

        graph_builder.add_node(NodeState.AUTH_CONTEXT_LOADER.value, self._auth_context_loader)
        graph_builder.add_node(NodeState.CONTEXTUALIZE_QUERY.value, contextualize_query_node)
        graph_builder.add_node(NodeState.INTENT_ROUTER.value, router_node)
        graph_builder.add_node(NodeState.CLARIFY_QUERY.value, clarify_query_node)
        graph_builder.add_node(NodeState.RETRIEVAL.value, self._retrieval)
        graph_builder.add_node(NodeState.RERANK.value, self._rerank)
        graph_builder.add_node(NodeState.GRADE.value, self._grade)
        graph_builder.add_node(NodeState.REWRITE_QUERY.value, self._rewrite)
        graph_builder.add_node(NodeState.ANSWER.value, self._answer)
        graph_builder.add_node(NodeState.FALLBACK_ANSWER.value, self._fallback)

        # 2.1 — graph order: AUTH → CONTEXTUALIZE_QUERY → INTENT_ROUTER → {CLARIFY | RETRIEVAL | FALLBACK}
        graph_builder.add_edge(START, NodeState.AUTH_CONTEXT_LOADER.value)
        graph_builder.add_edge(NodeState.AUTH_CONTEXT_LOADER.value, NodeState.CONTEXTUALIZE_QUERY.value)
        graph_builder.add_edge(NodeState.CONTEXTUALIZE_QUERY.value, NodeState.INTENT_ROUTER.value)
        # 2.1b — INTENT_ROUTER only routes to CLARIFY / RETRIEVAL / FALLBACK; REWRITE edge removed
        graph_builder.add_conditional_edges(
            NodeState.INTENT_ROUTER.value,
            self._route_after_router,
            {
                NodeState.CLARIFY_QUERY.value: NodeState.CLARIFY_QUERY.value,
                NodeState.RETRIEVAL.value: NodeState.RETRIEVAL.value,
                NodeState.FALLBACK_ANSWER.value: NodeState.FALLBACK_ANSWER.value,
            },
        )
        graph_builder.add_edge(NodeState.CLARIFY_QUERY.value, END)
        graph_builder.add_edge(NodeState.RETRIEVAL.value, NodeState.RERANK.value)
        graph_builder.add_edge(NodeState.RERANK.value, NodeState.GRADE.value)
        graph_builder.add_conditional_edges(
            NodeState.GRADE.value,
            self._route_after_grade,
            {
                NodeState.ANSWER.value: NodeState.ANSWER.value,
                NodeState.REWRITE_QUERY.value: NodeState.REWRITE_QUERY.value,
                NodeState.FALLBACK_ANSWER.value: NodeState.FALLBACK_ANSWER.value,
            },
        )
        graph_builder.add_conditional_edges(
            NodeState.REWRITE_QUERY.value,
            self._route_after_rewrite,
            {
                NodeState.RETRIEVAL.value: NodeState.RETRIEVAL.value,
                NodeState.FALLBACK_ANSWER.value: NodeState.FALLBACK_ANSWER.value,
            },
        )
        graph_builder.add_edge(NodeState.ANSWER.value, END)
        graph_builder.add_edge(NodeState.FALLBACK_ANSWER.value, END)

        return graph_builder.compile()

    def _auth_context_loader(self, state: ChatState) -> ChatState:
        state["status"] = "auth_context_loaded"
        state["active_query"] = state.get("active_query") or state.get("current_query", "")
        state["answer_metadata"] = {
            **(state.get("answer_metadata", {}) or {}),
            "answer_prompt": CHATBOT_ANSWER_PROMPT,
        }
        return state

    def _retrieval(self, state: ChatState) -> ChatState:
        user = self.deps.user_resolver(state)
        query = resolve_retrieval_query(state)
        state["answer_metadata"] = {
            **(state.get("answer_metadata", {}) or {}),
            "retrieval_query_used": query,
        }
        result = self.deps.retrieval_service.search(user=user, query=query, top_k=5)
        state["retrieved_docs"] = result.resolved_documents
        state["selected_version_cluster"] = result.selected_version_cluster
        state["selected_chunks"] = result.selected_chunks
        state["clean_context"] = result.clean_context
        state["resolution_reason"] = result.resolution_reason
        state["retrieval_contract"] = {
            "allowed_document_ids": [str(doc_id) for doc_id in result.contract.allowed_document_ids],
            "role_name": result.contract.role_name,
            "role_id": str(result.contract.role_id) if result.contract.role_id else None,
            "now_utc": result.contract.now_utc.isoformat(),
            "version_resolution": {
                "selected_version_key": result.version_resolution.selected_version_key,
                "resolution_reason": result.version_resolution.resolution_reason,
                "clean_context": result.clean_context,
                "cluster_summaries": result.version_resolution.cluster_summaries or [],
            },
        }
        if not result.contract.allowed_document_ids:
            state["fallback_reason"] = "no_permission"
            state["status"] = "retrieval_no_permission"
            return state
        if not result.selected_chunks:
            state["fallback_reason"] = "no_valid_effective_document"
            state["status"] = "retrieval_no_valid_document"
            return state
        if not result.clean_context.strip():
            state["fallback_reason"] = "empty_clean_context"
            state["status"] = "retrieval_no_clean_context"
            return state
        state["status"] = "retrieved"
        return state

    def _rerank(self, state: ChatState) -> ChatState:
        docs = state.get("selected_chunks", []) or state.get("retrieved_docs", [])
        docs.sort(
            key=lambda doc: float(
                doc.get("normalized_score", doc.get("score", 0.0)) or 0.0
            ),
            reverse=True,
        )
        if state.get("selected_chunks"):
            state["selected_chunks"] = docs
        else:
            state["retrieved_docs"] = docs
        state["status"] = "reranked"
        return state

    def _grade(self, state: ChatState) -> ChatState:
        docs = state.get("selected_chunks", []) or state.get("retrieved_docs", [])
        if not docs:
            state["grade"] = "no"
            state["status"] = "graded_no_docs"
            state["answer_metadata"] = {
                **(state.get("answer_metadata") or {}),
                "reason": "no_documents",
            }
            return state

        context = self._build_context_from_chunks(docs)
        if not context.strip():
            state["grade"] = "no"
            state["status"] = "graded_no_context"
            state["answer_metadata"] = {
                **(state.get("answer_metadata") or {}),
                "reason": "no_clean_context",
            }
            return state

        top_doc = docs[0]
        top_score, _, score_source, is_fallback = resolve_grade_score(top_doc)
        language, language_resolution_method = resolve_grade_language(state)
        threshold = resolve_confidence_threshold(language=language, is_fallback=is_fallback)
        state["clean_context"] = context
        state["grade"] = "yes" if top_score >= threshold else "no"
        state["status"] = "graded"
        grade_metadata: dict[str, Any] = {
            **(state.get("answer_metadata", {}) or {}),
            "reason": "sufficient_context" if state["grade"] == "yes" else "low_confidence",
            "top_score": top_score,
            "threshold": threshold,
            "is_fallback": is_fallback,
            "score_source": score_source,
            "resolved_language": language,
            "language_resolution_method": language_resolution_method,
        }
        if top_doc.get("rerank_score") is not None:
            grade_metadata["raw_top_score"] = float(top_doc.get("rerank_score", 0.0) or 0.0)
        if top_doc.get("normalized_score") is not None:
            grade_metadata["normalized_top_score"] = float(top_doc.get("normalized_score", 0.0) or 0.0)
        elif top_doc.get("score") is not None:
            grade_metadata["normalized_top_score"] = float(top_doc.get("score", 0.0) or 0.0)
        state["answer_metadata"] = grade_metadata
        return state

    def _rewrite(self, state: ChatState) -> ChatState:
        return grade_retry_rewrite(state)

    def _answer(self, state: ChatState) -> ChatState:
        docs = (
            state.get("selected_chunks", [])
            or state.get("retrieved_docs", [])
            or []
        )
        if not docs:
            state["fallback_reason"] = "no_documents"
            return self._fallback(state)

        # 2.2 — answer uses contextualized_query (standalone rewrite) as the displayed question
        query = (
            state.get("contextualized_query")
            or state.get("current_query", "")
        )
        context = self._build_context_from_chunks(docs)
        state["clean_context"] = context
        if not context.strip():
            state["fallback_reason"] = "no_clean_context"
            return self._fallback(state)

        citations = []
        for idx, doc in enumerate(docs[:5], start=1):
            page_number = int(doc.get("page_number", doc.get("page", 0)) or 0)
            # 4.1b — propagate block_id from the nested retrieval citation metadata
            # and document_version_id (null until ingestion produces it). These are
            # snapshot fields persisted to message_citations; deep-links may not
            # resolve against newer document versions.
            citation_meta = doc.get("citation") or {}
            block_id = doc.get("block_id") or citation_meta.get("block_id") or None
            citations.append(
                {
                    "citation_no": idx,
                    "document_id": doc.get("document_id", ""),
                    "document_version_id": doc.get("document_version_id") or None,
                    "block_id": block_id,
                    "page_number": page_number,
                    "chunk_text": doc.get("snippet", doc.get("content", "")),
                    "chunk_id": doc.get("chunk_id", ""),
                    "source_title": doc.get("source_title", doc.get("document_id", "")),
                }
            )

        state["citations"] = citations
        answer_language = self._resolve_answer_language(state)
        if state.get("stream"):
            # Streaming path: build the prompt now, defer token generation to the
            # SSE response so the router can stream deltas without blocking here.
            state["stream_prompt"] = self._build_answer_prompt(
                query=query,
                context=context,
                citations=citations,
                language=answer_language,
            )
            state["stream_ready"] = True
            state["status"] = "success"
            state["partial_success"] = False
            state["answer"] = None
            return state
        try:
            state["answer"] = self._generate_grounded_answer(
                query=query,
                context=context,
                citations=citations,
                language=answer_language,
            )
            state["status"] = "success"
            state["partial_success"] = False
        except Exception as exc:
            state["answer"] = None
            state["status"] = "partial_success"
            state["partial_success"] = True
            state["error"] = {
                "code": "LLM_GENERATION_FAILED",
                "message": "Answer generation failed after successful retrieval.",
                "details": {"error": str(exc)},
            }
        return state

    def _fallback(self, state: ChatState) -> ChatState:
        reason = state.get("fallback_reason") or state.get("resolution_reason", "no_valid_context")
        abstain_reason = "no_context" if reason in {
            "no_documents",
            "no_clean_context",
            "no_permission",
            "no_valid_effective_document",
            "empty_clean_context",
        } else "low_confidence"
        state["answer"] = None
        state["abstain"] = True
        state["abstain_reason"] = abstain_reason
        state["status"] = "abstain"
        state["answer_metadata"] = {
            "reason": reason,
            "abstain_reason": abstain_reason,
        }
        state["error"] = {
            "code": "ABSTAINED",
            "message": "Insufficient authorized context to answer confidently.",
            "details": {"reason": reason},
        }
        state["clarification_prompt"] = (
            "Can you provide more specific keywords, document title, or timeframe so I can retrieve the right policy?"
        )
        state["citations"] = []
        return state

    def _route_after_router(self, state: ChatState) -> str:
        node_state = state.get("node_state", NodeState.FALLBACK_ANSWER.value)
        return str(node_state)

    def _route_after_grade(self, state: ChatState) -> str:
        grade = state.get("grade", "unknown")
        metadata = state.get("answer_metadata", {})
        reason = str(metadata.get("reason", "unknown"))
        if grade == "yes":
            return NodeState.ANSWER.value
        if reason in {"no_documents", "no_clean_context"}:
            state["fallback_reason"] = reason
            return NodeState.FALLBACK_ANSWER.value
        retry_count = int(state.get("retry_count", 0))
        if retry_count >= 3:
            state["fallback_reason"] = "rewrite_budget_exhausted"
            return NodeState.FALLBACK_ANSWER.value
        return NodeState.REWRITE_QUERY.value

    def _route_after_rewrite(self, state: ChatState) -> str:
        retry_count = int(state.get("retry_count", 0))
        if retry_count > 3:
            return NodeState.FALLBACK_ANSWER.value
        return NodeState.RETRIEVAL.value

    def _build_answer_prompt(
        self,
        *,
        query: str,
        context: str,
        citations: list[dict[str, Any]],
        language: str = "unknown",
    ) -> str:
        citation_block = "\n".join(
            f"[{citation['citation_no']}] doc={citation['document_id']} page={citation['page_number']}"
            for citation in citations
        )
        language_instruction = self._answer_language_instruction(language)
        return (
            f"{CHATBOT_ANSWER_PROMPT}\n\n"
            f"{language_instruction}\n"
            f"User question: {query}\n\n"
            "You MUST cite evidence inline using [n] markers that map to the citations list.\n"
            "Return one concise answer paragraph only.\n\n"
            f"<context>\n{context}\n</context>\n\n"
            f"Citations:\n{citation_block}"
        )

    @staticmethod
    def _resolve_answer_language(state: ChatState) -> str:
        metadata = state.get("answer_metadata") or {}
        resolved = str(metadata.get("resolved_language") or "").strip().lower()
        if resolved in {"vi", "en", "mixed"}:
            return resolved
        language, _ = resolve_grade_language(state)
        if language in {"vi", "en", "mixed"}:
            return language
        return str(state.get("language") or "unknown")

    @staticmethod
    def _answer_language_instruction(language: str) -> str:
        normalized = (language or "unknown").strip().lower()
        if normalized == "vi":
            return "Respond in Vietnamese."
        if normalized == "en":
            return "Respond in English."
        if normalized == "mixed":
            return (
                "Match the user's language mix in your answer, prioritizing Vietnamese "
                "if the query is primarily Vietnamese."
            )
        return "Respond in the same language as the user's question when it is clear."

    def _generate_grounded_answer(
        self,
        *,
        query: str,
        context: str,
        citations: list[dict[str, Any]],
        language: str = "unknown",
    ) -> str:
        prompt = self._build_answer_prompt(query=query, context=context, citations=citations, language=language)
        return gemini_generate_content(
            prompt=prompt,
            model=get_settings().GEMINI_CHAT_MODEL,
            temperature=0.2,
            system_instruction=ANSWER_SYSTEM_INSTRUCTION,
        )

    def _build_answer_text(self, *, query: str, context: str, citations: list[dict[str, Any]]) -> str:
        if not context.strip():
            return "No relevant authorized information was found."
        citation_lines = []
        for citation in citations:
            citation_lines.append(
                f"[{citation['citation_no']}] doc={citation['document_id']} page={citation['page_number']}"
            )
        citation_block = "\n".join(citation_lines)
        return (
            f"Answer for: {query}\n\n"
            f"Context:\n{context}\n\n"
            f"Citations:\n{citation_block}"
        )

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        normalized = " ".join(str(text or "").split())
        if not normalized:
            return 0
        # Gemini token budget approximation (roughly 4 chars/token for English-like text).
        return max(1, len(normalized) // 4)

    def _count_tokens_with_fallback(self, text: str) -> int:
        normalized = " ".join(str(text or "").split())
        if not normalized:
            return 0
        try:
            return max(1, int(gemini_count_tokens(text=normalized, model=get_settings().GEMINI_CHAT_MODEL)))
        except Exception:
            return self._estimate_tokens(normalized)

    def _truncate_to_budget(self, text: str, token_budget: int) -> str:
        if token_budget <= 0:
            return ""
        estimated = self._estimate_tokens(text)
        if estimated <= token_budget:
            return text

        max_chars = max(1, token_budget * 4)
        candidate = text[:max_chars]
        sentence_endings = [candidate.rfind("."), candidate.rfind("!"), candidate.rfind("?"), candidate.rfind("\n")]
        cut_idx = max(sentence_endings)
        if cut_idx > max_chars * 0.4:
            return candidate[: cut_idx + 1].strip()
        return candidate.strip()

    def _build_context_from_chunks(self, chunks: list[dict[str, Any]]) -> str:
        if not chunks:
            return ""

        token_budget = int(get_settings().MAX_CONTEXT_TOKENS or 30000)
        if token_budget <= 0:
            return ""

        ordered_chunks = sorted(
            chunks,
            key=lambda item: float(item.get("normalized_score", item.get("score", 0.0)) or 0.0),
            reverse=True,
        )
        context_parts: list[str] = []
        used_tokens = 0

        for index, chunk in enumerate(ordered_chunks):
            chunk_text = str(chunk.get("content", "") or "").strip()
            if not chunk_text:
                continue
            chunk_tokens = self._count_tokens_with_fallback(chunk_text)
            remaining = token_budget - used_tokens
            if remaining <= 0:
                break

            if chunk_tokens <= remaining:
                context_parts.append(chunk_text)
                used_tokens += chunk_tokens
                continue

            # Never skip the top-ranked chunk silently; include a bounded snippet.
            if index == 0:
                truncated = self._truncate_to_budget(chunk_text, remaining)
                if truncated:
                    context_parts.append(truncated)
            break

        return "\n\n".join(part for part in context_parts if part)
