from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph
from openai import OpenAI

from app.core.config import get_settings
from app.core.langgraph_flow import ChatState, NodeState, clarify_query_node, router_node
from app.prompts.chatbot_answer import CHATBOT_ANSWER_PROMPT
from app.core.retrieval import RetrievalResult, RetrievalService
from app.model.user import User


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
        graph_builder.add_node(NodeState.INTENT_ROUTER.value, router_node)
        graph_builder.add_node(NodeState.CLARIFY_QUERY.value, clarify_query_node)
        graph_builder.add_node(NodeState.RETRIEVAL.value, self._retrieval)
        graph_builder.add_node(NodeState.RERANK.value, self._rerank)
        graph_builder.add_node(NodeState.GRADE.value, self._grade)
        graph_builder.add_node(NodeState.REWRITE_QUERY.value, self._rewrite)
        graph_builder.add_node(NodeState.ANSWER.value, self._answer)
        graph_builder.add_node(NodeState.FALLBACK_ANSWER.value, self._fallback)

        graph_builder.add_edge(START, NodeState.AUTH_CONTEXT_LOADER.value)
        graph_builder.add_edge(NodeState.AUTH_CONTEXT_LOADER.value, NodeState.INTENT_ROUTER.value)
        graph_builder.add_conditional_edges(
            NodeState.INTENT_ROUTER.value,
            self._route_after_router,
            {
                NodeState.CLARIFY_QUERY.value: NodeState.CLARIFY_QUERY.value,
                NodeState.REWRITE_QUERY.value: NodeState.REWRITE_QUERY.value,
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
        query = state.get("active_query") or state.get("current_query", "")
        state["current_query"] = query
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
        docs = state.get("retrieved_docs", [])
        docs.sort(key=lambda doc: float(doc.get("score", 0.0) or 0.0), reverse=True)
        state["retrieved_docs"] = docs
        state["status"] = "reranked"
        return state

    def _grade(self, state: ChatState) -> ChatState:
        docs = state.get("retrieved_docs", [])
        context = state.get("clean_context", "")
        if not docs:
            state["grade"] = "no"
            state["status"] = "graded_no_docs"
            state["answer_metadata"] = {
                "reason": "no_documents",
            }
            return state

        top_score = max(float(doc.get("score", 0.0) or 0.0) for doc in docs)
        context_len = len(context.strip())
        if not context.strip():
            state["grade"] = "no"
            state["status"] = "graded_no_context"
            state["answer_metadata"] = {
                "reason": "no_clean_context",
                "top_score": top_score,
            }
            return state

        state["grade"] = "yes" if top_score >= 0.35 and context_len >= 20 else "no"
        state["status"] = "graded"
        state["answer_metadata"] = {
            "reason": "sufficient_context" if state["grade"] == "yes" else "low_confidence",
            "top_score": top_score,
            "context_length": context_len,
        }
        return state

    def _rewrite(self, state: ChatState) -> ChatState:
        retry_count = int(state.get("retry_count", 0)) + 1
        state["retry_count"] = retry_count
        if retry_count > 3:
            state["node_state"] = NodeState.FALLBACK_ANSWER.value
            state["status"] = "rewrite_budget_exhausted"
            return state

        current_query = state.get("current_query", "")
        state["current_query"] = f"{current_query} relevant policy current version"
        state["status"] = "query_rewritten"
        state["node_state"] = NodeState.RETRIEVAL.value
        return state

    def _answer(self, state: ChatState) -> ChatState:
        docs = state.get("selected_chunks", []) or state.get("retrieved_docs", [])
        query = state.get("current_query", "")
        context = state.get("clean_context", "")
        if not context.strip():
            state["status"] = "answer_skipped_no_clean_context"
            return self._fallback(state)

        citations = []
        for idx, doc in enumerate(docs[:5], start=1):
            citations.append(
                {
                    "citation_no": idx,
                    "document_id": doc.get("document_id", ""),
                    "page_number": doc.get("page", 0),
                    "chunk_text": doc.get("content", ""),
                    "chunk_id": doc.get("chunk_id", ""),
                    "source_title": doc.get("document_id", ""),
                }
            )

        state["citations"] = citations
        state["answer"] = self._generate_grounded_answer(query=query, context=context, citations=citations)
        state["status"] = "answered"
        return state

    def _fallback(self, state: ChatState) -> ChatState:
        reason = state.get("fallback_reason") or state.get("resolution_reason", "no_valid_context")
        state["answer"] = (
            "I could not find enough authorized and relevant context in the current knowledge base. "
            f"Resolution reason: {reason}. "
            "Please refine the question or provide more specific document references."
        )
        state["citations"] = []
        state["status"] = "fallback_answered"
        state["answer_metadata"] = {"reason": reason}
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

    def _generate_grounded_answer(self, *, query: str, context: str, citations: list[dict[str, Any]]) -> str:
        settings = get_settings()
        api_key = settings.OPENAI_API_KEY
        if not api_key:
            return self._build_answer_text(query=query, context=context, citations=citations)

        try:
            client = OpenAI(api_key=api_key)
            citation_block = "\n".join(
                f"[{citation['citation_no']}] doc={citation['document_id']} page={citation['page_number']}"
                for citation in citations
            )
            prompt = (
                f"{CHATBOT_ANSWER_PROMPT}\n\n"
                f"User question: {query}\n\n"
                f"Context:\n{context}\n\n"
                f"Citations:\n{citation_block}"
            )
            response = client.responses.create(
                model="gpt-4.1-mini",
                input=[
                    {"role": "system", "content": "Return only the final answer text."},
                    {"role": "user", "content": prompt},
                ],
            )
            text = getattr(response, "output_text", None)
            if not text and getattr(response, "output", None):
                try:
                    text = response.output[0].content[0].text  # type: ignore[index]
                except Exception:
                    text = ""
            return str(text or "").strip() or self._build_answer_text(query=query, context=context, citations=citations)
        except Exception:
            return self._build_answer_text(query=query, context=context, citations=citations)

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
