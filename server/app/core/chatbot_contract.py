from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.helpers.role_helpers import normalize_role_name, resolve_user_role_name
from app.model.document import Document
from app.model.document_membership import DocumentMembership
from app.model.document_permission import DocumentPermission
from app.model.role import Role
from app.model.user import User


@dataclass(slots=True)
class RetrievalContract:
    """
    Source-of-truth contract for chatbot retrieval.

    The chatbot MUST only retrieve documents that satisfy all of:
    1) Permission gate: user has direct membership OR role-based permission.
    2) Document lifecycle gate: status == 'ready' and deleted_at is NULL.
    3) Effective-date gate: effective_date is NULL OR effective_date <= now.
    """

    user_id: UUID
    role_id: UUID | None
    role_name: str
    allowed_document_ids: set[UUID]
    now_utc: datetime

    def to_qdrant_filter(self) -> dict[str, Any]:
        """
        Build an allowlist-first Qdrant payload filter.

        Note:
        - Postgres is still the source of truth for authorization.
        - Qdrant role_allowed is optional optimization and should not replace DB checks.
        """
        if not self.allowed_document_ids:
            return {
                "must": [
                    {"key": "document_id", "match": {"value": "__none__"}},
                ]
            }

        must_filters: list[dict[str, Any]] = [
            {
                "key": "document_id",
                "match": {"any": [str(doc_id) for doc_id in self.allowed_document_ids]},
            },
            {"key": "is_active", "match": {"value": True}},
            {
                "should": [
                    {"key": "effective_date", "is_null": True},
                    {
                        "key": "effective_date",
                        "range": {"lte": self.now_utc.isoformat()},
                    },
                ]
            },
        ]

        return {"must": must_filters}


class ChatbotContractService:
    """
    Step 1 implementation: RBAC + retrieval contract aligned with current schema.

    This service centralizes all permission/lifecycle/effective-date rules so
    LangGraph nodes and API endpoints can reuse one consistent contract.
    """

    @staticmethod
    def resolve_retrieval_contract(db: Session, user: User) -> RetrievalContract:
        now_utc = datetime.now(timezone.utc)
        role_name = resolve_user_role_name(user)
        if not role_name:
            role_name = normalize_role_name(user.role)

        ready_active_effective_clause = and_(
            Document.status == "ready",
            Document.deleted_at.is_(None),
            or_(Document.effective_date.is_(None), Document.effective_date <= now_utc),
        )

        # 1) Direct user-level access via memberships.
        membership_stmt = (
            select(Document.id)
            .join(DocumentMembership, DocumentMembership.document_id == Document.id)
            .where(
                and_(
                    DocumentMembership.user_id == user.id,
                    ready_active_effective_clause,
                )
            )
        )

        allowed_document_ids = set(db.execute(membership_stmt).scalars().all())

        # 2) Role-based access via document_permissions (if role_id exists).
        if user.role_id is not None:
            role_stmt = (
                select(Document.id)
                .join(DocumentPermission, DocumentPermission.document_id == Document.id)
                .where(
                    and_(
                        DocumentPermission.role_id == user.role_id,
                        ready_active_effective_clause,
                    )
                )
            )
            allowed_document_ids.update(db.execute(role_stmt).scalars().all())

        return RetrievalContract(
            user_id=user.id,
            role_id=user.role_id,
            role_name=role_name,
            allowed_document_ids=allowed_document_ids,
            now_utc=now_utc,
        )

    @staticmethod
    def assert_document_access(contract: RetrievalContract, document_id: UUID) -> bool:
        return document_id in contract.allowed_document_ids

    @staticmethod
    def get_role_name_by_id(db: Session, role_id: UUID | None) -> str:
        if role_id is None:
            return ""
        stmt = select(Role.name).where(Role.id == role_id)
        result = db.execute(stmt).scalar_one_or_none()
        return normalize_role_name(result)
