from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_allowed_document_filter(document_ids: list[str], *, now_iso: str | None = None) -> dict[str, Any]:
    now_iso = now_iso or _now_iso()
    if not document_ids:
        return {
            "must": [
                {"key": "document_id", "match": {"value": "__none__"}},
            ]
        }

    return {
        "must": [
            {
                "key": "document_id",
                "match": {"any": document_ids},
            },
            {"key": "is_active", "match": {"value": True}},
            {
                "should": [
                    {"key": "effective_date", "is_null": True},
                    {"key": "effective_date", "range": {"lte": now_iso}},
                ]
            },
        ]
    }


def build_role_filter(role_names: list[str] | None) -> dict[str, Any]:
    if not role_names:
        return {}

    return {
        "must": [
            {
                "key": "role_allowed",
                "match": {"any": role_names},
            }
        ]
    }


def merge_filters(*filters: dict[str, Any]) -> dict[str, Any]:
    must: list[dict[str, Any]] = []
    should: list[dict[str, Any]] = []
    for flt in filters:
        if not flt:
            continue
        if "must" in flt:
            must.extend(flt["must"])
        if "should" in flt:
            should.extend(flt["should"])
        if not any(key in flt for key in ("must", "should")):
            must.append(flt)
    payload: dict[str, Any] = {}
    if must:
        payload["must"] = must
    if should:
        payload["should"] = should
    return payload
