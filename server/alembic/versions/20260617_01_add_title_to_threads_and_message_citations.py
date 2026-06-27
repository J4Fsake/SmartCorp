"""Add title to threads and create message_citations table.

Revision ID: 20260617_01
Revises: 20260611_02
Create Date: 2026-06-17 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260617_01"
down_revision = "20260611_02"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def _index_exists(index_name: str, table_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return any(ix["name"] == index_name for ix in inspector.get_indexes(table_name))


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return any(c["name"] == column_name for c in inspector.get_columns(table_name))


def upgrade() -> None:
    # 1.1 — threads.title
    if not _column_exists("threads", "title"):
        op.add_column("threads", sa.Column("title", sa.String(), nullable=True))

    # threads(user_id, updated_at DESC) index for sidebar listing
    if not _index_exists("ix_threads_user_id_updated_at", "threads"):
        op.create_index(
            "ix_threads_user_id_updated_at",
            "threads",
            ["user_id", sa.text("updated_at DESC")],
            unique=False,
        )

    # 1.2 — message_citations table
    if not _table_exists("message_citations"):
        op.create_table(
            "message_citations",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("document_version_id", sa.String(), nullable=True),
            sa.Column("chunk_id", sa.String(), nullable=False),
            sa.Column("block_id", sa.String(), nullable=True),
            sa.Column("citation_no", sa.Integer(), nullable=False),
            sa.Column("page_number", sa.Integer(), nullable=True),
            sa.Column("source_title", sa.String(), nullable=True),
            sa.Column("snippet", sa.Text(), nullable=True),
            sa.Column("is_orphaned", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_message_citations_message_id", "message_citations", ["message_id"])
        op.create_index("ix_message_citations_document_id", "message_citations", ["document_id"])


def downgrade() -> None:
    if _table_exists("message_citations"):
        op.drop_index("ix_message_citations_document_id", table_name="message_citations")
        op.drop_index("ix_message_citations_message_id", table_name="message_citations")
        op.drop_table("message_citations")

    if _index_exists("ix_threads_user_id_updated_at", "threads"):
        op.drop_index("ix_threads_user_id_updated_at", table_name="threads")

    if _column_exists("threads", "title"):
        op.drop_column("threads", "title")
