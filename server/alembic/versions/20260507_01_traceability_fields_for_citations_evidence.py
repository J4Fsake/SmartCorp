"""Add traceability fields to citation and evidence tables

Revision ID: 20260507_01
Revises: 20260505_02
Create Date: 2026-05-07 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260507_01"
down_revision = "20260505_02"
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
    if not _column_exists("document_citations", "file_url"):
        op.add_column("document_citations", sa.Column("file_url", sa.Text(), nullable=True))
    if not _column_exists("document_citations", "parent_id"):
        op.add_column("document_citations", sa.Column("parent_id", sa.String(), nullable=True))
    if not _column_exists("document_citations", "chunk_id"):
        op.add_column("document_citations", sa.Column("chunk_id", sa.String(), nullable=True))
    if not _column_exists("document_citations", "chunk_order"):
        op.add_column("document_citations", sa.Column("chunk_order", sa.Integer(), nullable=True))
    if not _index_exists("document_citations", "ix_document_citations_chunk_id"):
        op.create_index("ix_document_citations_chunk_id", "document_citations", ["chunk_id"], unique=False)

    if not _column_exists("document_evidence", "file_url"):
        op.add_column("document_evidence", sa.Column("file_url", sa.Text(), nullable=True))
    if not _column_exists("document_evidence", "parent_id"):
        op.add_column("document_evidence", sa.Column("parent_id", sa.String(), nullable=True))
    if not _column_exists("document_evidence", "chunk_id"):
        op.add_column("document_evidence", sa.Column("chunk_id", sa.String(), nullable=True))
    if not _column_exists("document_evidence", "chunk_order"):
        op.add_column("document_evidence", sa.Column("chunk_order", sa.Integer(), nullable=True))
    if not _index_exists("document_evidence", "ix_document_evidence_chunk_id"):
        op.create_index("ix_document_evidence_chunk_id", "document_evidence", ["chunk_id"], unique=False)


def downgrade() -> None:
    if _index_exists("document_evidence", "ix_document_evidence_chunk_id"):
        op.drop_index("ix_document_evidence_chunk_id", table_name="document_evidence")
    if _column_exists("document_evidence", "chunk_order"):
        op.drop_column("document_evidence", "chunk_order")
    if _column_exists("document_evidence", "chunk_id"):
        op.drop_column("document_evidence", "chunk_id")
    if _column_exists("document_evidence", "parent_id"):
        op.drop_column("document_evidence", "parent_id")
    if _column_exists("document_evidence", "file_url"):
        op.drop_column("document_evidence", "file_url")

    if _index_exists("document_citations", "ix_document_citations_chunk_id"):
        op.drop_index("ix_document_citations_chunk_id", table_name="document_citations")
    if _column_exists("document_citations", "chunk_order"):
        op.drop_column("document_citations", "chunk_order")
    if _column_exists("document_citations", "chunk_id"):
        op.drop_column("document_citations", "chunk_id")
    if _column_exists("document_citations", "parent_id"):
        op.drop_column("document_citations", "parent_id")
    if _column_exists("document_citations", "file_url"):
        op.drop_column("document_citations", "file_url")
