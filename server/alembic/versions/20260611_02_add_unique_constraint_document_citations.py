"""Add unique constraint on (document_id, chunk_id) to document_citations.

Revision ID: 20260611_02
Revises: 20260611_01
Create Date: 2026-06-11 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20260611_02"
down_revision = "20260611_01"
branch_labels = None
depends_on = None


def _constraint_exists(table_name: str, constraint_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return constraint_name in {c["name"] for c in inspector.get_unique_constraints(table_name)}


def upgrade() -> None:
    # Deduplicate any existing rows that would violate the new constraint,
    # keeping the most recently created row for each (document_id, chunk_id) pair.
    # Rows with a NULL chunk_id are legacy records and are left untouched
    # (Postgres treats NULLs as distinct for unique constraints).
    op.execute(sa.text("""
        DELETE FROM document_citations
        WHERE chunk_id IS NOT NULL
          AND id NOT IN (
            SELECT DISTINCT ON (document_id, chunk_id) id
            FROM document_citations
            WHERE chunk_id IS NOT NULL
            ORDER BY document_id, chunk_id, created_at DESC
        )
    """))

    if not _constraint_exists("document_citations", "uq_document_citations_document_chunk"):
        op.create_unique_constraint(
            "uq_document_citations_document_chunk",
            "document_citations",
            ["document_id", "chunk_id"],
        )


def downgrade() -> None:
    if _constraint_exists("document_citations", "uq_document_citations_document_chunk"):
        op.drop_constraint(
            "uq_document_citations_document_chunk",
            "document_citations",
            type_="unique",
        )
