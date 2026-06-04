"""Add document citations and evidence tables

Revision ID: 20260505_01
Revises: 20260417_01
Create Date: 2026-05-05 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "20260505_01"
down_revision = "20260417_01"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return index_name in {index["name"] for index in inspector.get_indexes(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    document_columns = {column["name"] for column in inspector.get_columns("documents")}
    add_document_columns = []
    if "page_count" not in document_columns:
        add_document_columns.append(sa.Column("page_count", sa.Integer(), nullable=True))
    if "table_count" not in document_columns:
        add_document_columns.append(sa.Column("table_count", sa.Integer(), nullable=True))
    if "ocr_region_count" not in document_columns:
        add_document_columns.append(sa.Column("ocr_region_count", sa.Integer(), nullable=True))
    for column in add_document_columns:
        op.add_column("documents", column)

    if not _table_exists("document_citations"):
        op.create_table(
            "document_citations",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("page_number", sa.Integer(), nullable=False),
            sa.Column("source_type", sa.String(), nullable=False),
            sa.Column("snippet", sa.Text(), nullable=False),
            sa.Column("block_id", sa.String(), nullable=False),
            sa.Column("confidence", sa.Float(), nullable=True),
            sa.Column("bbox", sa.Text(), nullable=True),
            sa.Column("source_hash", sa.String(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
            sa.ForeignKeyConstraint(["document_id"], ["documents.id"], name="fk_document_citations_document_id", ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )

    if not _index_exists("document_citations", "ix_document_citations_document_id"):
        op.create_index("ix_document_citations_document_id", "document_citations", ["document_id"], unique=False)

    if not _index_exists("document_citations", "ix_document_citations_block_id"):
        op.create_index("ix_document_citations_block_id", "document_citations", ["block_id"], unique=False)

    if not _table_exists("document_evidence"):
        op.create_table(
            "document_evidence",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("page_number", sa.Integer(), nullable=False),
            sa.Column("block_id", sa.String(), nullable=False),
            sa.Column("source_type", sa.String(), nullable=False),
            sa.Column("evidence_kind", sa.String(), nullable=True),
            sa.Column("snippet", sa.Text(), nullable=False),
            sa.Column("confidence", sa.Float(), nullable=True),
            sa.Column("bbox", sa.Text(), nullable=True),
            sa.Column("source_hash", sa.String(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
            sa.ForeignKeyConstraint(["document_id"], ["documents.id"], name="fk_document_evidence_document_id", ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )

    if not _index_exists("document_evidence", "ix_document_evidence_document_id"):
        op.create_index("ix_document_evidence_document_id", "document_evidence", ["document_id"], unique=False)

    if not _index_exists("document_evidence", "ix_document_evidence_block_id"):
        op.create_index("ix_document_evidence_block_id", "document_evidence", ["block_id"], unique=False)


def downgrade() -> None:
    if _index_exists("document_evidence", "ix_document_evidence_block_id"):
        op.drop_index("ix_document_evidence_block_id", table_name="document_evidence")
    if _index_exists("document_evidence", "ix_document_evidence_document_id"):
        op.drop_index("ix_document_evidence_document_id", table_name="document_evidence")
    if _table_exists("document_evidence"):
        op.drop_table("document_evidence")

    if _index_exists("document_citations", "ix_document_citations_block_id"):
        op.drop_index("ix_document_citations_block_id", table_name="document_citations")
    if _index_exists("document_citations", "ix_document_citations_document_id"):
        op.drop_index("ix_document_citations_document_id", table_name="document_citations")
    if _table_exists("document_citations"):
        op.drop_table("document_citations")
