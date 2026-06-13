"""Add unique constraint on (document_id, chunk_id) to document_evidence.

Revision ID: 20260611_01
Revises: 20260607_01
Create Date: 2026-06-11 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20260611_01"
down_revision = "20260607_01"
branch_labels = None
depends_on = None


def _constraint_exists(table_name: str, constraint_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return constraint_name in {c["name"] for c in inspector.get_unique_constraints(table_name)}


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return index_name in {i["name"] for i in inspector.get_indexes(table_name)}


def upgrade() -> None:
    # Deduplicate any existing rows that would violate the new constraint,
    # keeping the most recently created row for each (document_id, chunk_id) pair.
    op.execute(sa.text("""
        DELETE FROM document_evidence
        WHERE id NOT IN (
            SELECT DISTINCT ON (document_id, chunk_id) id
            FROM document_evidence
            ORDER BY document_id, chunk_id, created_at DESC
        )
    """))

    if not _constraint_exists("document_evidence", "uq_document_evidence_document_chunk"):
        op.create_unique_constraint(
            "uq_document_evidence_document_chunk",
            "document_evidence",
            ["document_id", "chunk_id"],
        )


def downgrade() -> None:
    if _constraint_exists("document_evidence", "uq_document_evidence_document_chunk"):
        op.drop_constraint(
            "uq_document_evidence_document_chunk",
            "document_evidence",
            type_="unique",
        )
