"""Align document_citations table with current ORM model.

Revision ID: 20260528_01
Revises: 20260526_02
Create Date: 2026-05-28 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20260528_01"
down_revision = "20260526_02"
branch_labels = None
depends_on = None


EXPECTED_COLUMNS = {
    "id",
    "document_id",
    "document_version_id",
    "chunk_id",
    "block_id",
    "page_number",
    "source_type",
    "snippet",
    "source_hash",
    "created_at",
}


def _inspector():
    return sa.inspect(op.get_bind())


def _existing_columns(table_name: str) -> set[str]:
    return {column["name"] for column in _inspector().get_columns(table_name)}


def upgrade() -> None:
    existing = _existing_columns("document_citations")

    for column_name in ("source_text", "chunk_index"):
        if column_name in existing:
            op.drop_column("document_citations", column_name)
            existing.remove(column_name)

    # Ensure the table still contains only the fields the current ORM model expects.
    # The ORM already defines snippet/source_hash and no longer defines source_text.
    remaining = _existing_columns("document_citations")
    extra_columns = sorted(remaining - EXPECTED_COLUMNS)
    if extra_columns:
        # Keep the migration explicit about any unexpected legacy columns that may exist.
        for column_name in extra_columns:
            op.drop_column("document_citations", column_name)



def downgrade() -> None:
    if "source_text" not in _existing_columns("document_citations"):
        op.add_column(
            "document_citations",
            sa.Column("source_text", sa.Text(), nullable=True),
        )
        op.execute(sa.text("UPDATE document_citations SET source_text = snippet WHERE source_text IS NULL"))
        op.alter_column("document_citations", "source_text", existing_type=sa.Text(), nullable=False)

    if "chunk_index" not in _existing_columns("document_citations"):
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
