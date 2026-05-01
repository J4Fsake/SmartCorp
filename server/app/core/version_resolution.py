from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(slots=True)
class VersionResolutionResult:
    selected_version_key: str
    selected_documents: list[dict[str, Any]]
    resolution_reason: str
    selected_clusters: list[dict[str, Any]] | None = None
    clean_context: str = ""
    cluster_summaries: list[dict[str, Any]] | None = None


class VersionResolver:
    """
    Soft version resolution for retrieval results.

    Rules:
    - Never mix documents from different effective-date versions when a newer
      version cluster is available.
    - Prefer the latest effective_date, then higher score, then stable order.
    - Deduplicate chunk-level duplicates before ranking.
    """

    @staticmethod
    def _parse_effective_date(value: Any) -> datetime | None:
        if value in (None, ""):
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        if isinstance(value, str):
            normalized = value.replace("Z", "+00:00")
            try:
                parsed = datetime.fromisoformat(normalized)
            except ValueError:
                return None
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        return None

    @staticmethod
    def _version_key(doc: dict[str, Any]) -> str:
        effective_date = VersionResolver._parse_effective_date(doc.get("effective_date"))
        if effective_date is None:
            return f"{doc.get('document_id', '')}:none"
        return f"{doc.get('document_id', '')}:{effective_date.isoformat()}"

    @staticmethod
    def deduplicate_documents(documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[tuple[str, str, str, int]] = set()
        deduped: list[dict[str, Any]] = []
        for doc in documents:
            key = (
                str(doc.get("document_id", "")),
                str(doc.get("chunk_id", "")),
                str(doc.get("content", "")),
                int(doc.get("order", 0) or 0),
            )
            if key in seen:
                continue
            seen.add(key)
            deduped.append(doc)
        return deduped

    @staticmethod
    def is_temporally_valid(doc: dict[str, Any], now: datetime | None = None) -> bool:
        now = now or datetime.now(timezone.utc)
        if not doc.get("is_active", True):
            return False
        effective_date = VersionResolver._parse_effective_date(doc.get("effective_date"))
        if effective_date is None:
            return True
        return effective_date <= now

    @staticmethod
    def resolve_latest_documents(documents: list[dict[str, Any]]) -> VersionResolutionResult:
        if not documents:
            return VersionResolutionResult(
                selected_version_key="",
                selected_documents=[],
                resolution_reason="no_valid_documents",
                selected_clusters=[],
                clean_context="",
                cluster_summaries=[],
            )

        clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for doc in documents:
            clusters[VersionResolver._version_key(doc)].append(doc)

        cluster_rankings: list[tuple[datetime, float, int, str, list[dict[str, Any]]]] = []
        summaries: list[dict[str, Any]] = []
        for key, cluster_docs in clusters.items():
            dates = [VersionResolver._parse_effective_date(doc.get("effective_date")) for doc in cluster_docs]
            latest_date = max((dt for dt in dates if dt is not None), default=datetime.min.replace(tzinfo=timezone.utc))
            top_score = max(float(doc.get("score", 0.0) or 0.0) for doc in cluster_docs)
            best_order = min(int(doc.get("order", 0) or 0) for doc in cluster_docs)
            cluster_rankings.append((latest_date, top_score, best_order, key, cluster_docs))
            summaries.append(
                {
                    "version_key": key,
                    "document_id": cluster_docs[0].get("document_id", ""),
                    "effective_date": latest_date.isoformat() if latest_date != datetime.min.replace(tzinfo=timezone.utc) else None,
                    "chunk_count": len(cluster_docs),
                    "top_score": top_score,
                }
            )

        cluster_rankings.sort(key=lambda item: (item[0], item[1], -item[2], item[3]), reverse=True)
        _, _, _, selected_key, selected_cluster = cluster_rankings[0]

        selected_cluster = sorted(
            selected_cluster,
            key=lambda doc: (
                str(doc.get("parent_id", "")),
                int(doc.get("order", 0) or 0),
                int(doc.get("page", 0) or 0),
                -float(doc.get("score", 0.0) or 0.0),
            ),
        )

        seen_texts: set[str] = set()
        clean_parts: list[str] = []
        unique_selected: list[dict[str, Any]] = []
        for chunk in selected_cluster:
            text = str(chunk.get("content", "")).strip()
            if not text or text in seen_texts:
                continue
            seen_texts.add(text)
            clean_parts.append(text)
            unique_selected.append(chunk)
        clean_context = "\n\n".join(clean_parts)

        return VersionResolutionResult(
            selected_version_key=selected_key,
            selected_documents=unique_selected,
            resolution_reason="latest_effective_cluster_selected",
            selected_clusters=[{"version_key": selected_key, "documents": unique_selected}],
            clean_context=clean_context,
            cluster_summaries=summaries,
        )
