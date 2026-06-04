from __future__ import annotations

"""
Canonical document identity/version semantics used by ingestion + retrieval.

- document_id: logical lineage identifier for a document family.
- document_version_id: concrete immutable version snapshot identifier.

These identifiers are distinct by contract and must always be passed explicitly.
No implicit fallback from document_version_id -> document_id is allowed.
"""

from dataclasses import dataclass
from typing import Any


class DocumentVersionContractError(ValueError):
    """Raised when document lineage/version contract is violated."""


@dataclass(frozen=True, slots=True)
class DocumentVersionRef:
    document_id: str
    document_version_id: str


def _require_non_empty(label: str, value: str | None) -> str:
    if value is None:
        raise DocumentVersionContractError(f"{label} is required")
    normalized = value.strip()
    if not normalized:
        raise DocumentVersionContractError(f"{label} must be a non-empty string")
    return normalized


def build_version_ref(*, document_id: str, document_version_id: str) -> DocumentVersionRef:
    lineage_id = _require_non_empty("document_id", document_id)
    version_id = _require_non_empty("document_version_id", document_version_id)
    return DocumentVersionRef(document_id=lineage_id, document_version_id=version_id)


def latest_version_predicate(model: Any):
    return model.is_active_version.is_(True)


def exact_version_predicate(model: Any, version_id: str):
    return model.id == version_id


def all_versions_predicate(model: Any):
    return model.id.is_not(None)
