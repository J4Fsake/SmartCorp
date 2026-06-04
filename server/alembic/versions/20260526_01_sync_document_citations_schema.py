"""Sync document citations schema with current model

Revision ID: 20260526_01
Revises: 20260507_01
Create Date: 2026-05-26 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20260526_01"
down_revision = "20260507_01"
branch_labels = None
depends_on = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return column_name in {column["name"] for column in inspector.get_columns(table_name)}


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return index_name in {index["name"] for index in inspector.get_indexes(table_name)}


def upgrade() -> None:
    # document_citations now persists only the active contract fields used by the ORM model.
    if _column_exists("document_citations", "source_text"):
        op.drop_column("document_citations", "source_text")

    if _column_exists("document_citations", "chunk_index"):
        op.drop_column("document_citations", "chunk_index")

    if not _index_exists("document_citations", "ix_document_citations_chunk_id") and _column_exists("document_citations", "chunk_id"):
        op.create_index("ix_document_citations_chunk_id", "document_citations", ["chunk_id"], unique=False)



def downgrade() -> None:
    if _index_exists("document_citations", "ix_document_citations_chunk_id"):
        op.drop_index("ix_document_citations_chunk_id", table_name="document_citations")

    if not _column_exists("document_citations", "source_text"):
        op.add_column(
            "document_citations",
            sa.Column("source_text", sa.Text(), nullable=True),
        )
        if _column_exists("document_citations", "snippet"):
            op.execute(sa.text("UPDATE document_citations SET source_text = snippet WHERE source_text IS NULL"))
        op.alter_column("document_citations", "source_text", existing_type=sa.Text(), nullable=False)

    if not _column_exists("document_citations", "chunk_index"):
        op.add_column(
            "document_citations",
            sa.Column("chunk_index", sa.Integer(), nullable=False, server_default=sa.text("0")),
        )
        op.alter_column(
            "document_citations",
            "chunk_index",
            existing_type=sa.Integer(),
            server_default=None,
            nullable=False,
        )
