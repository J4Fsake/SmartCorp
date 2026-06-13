"""Add threads and messages tables for chat persistence.

Revision ID: 20260607_01
Revises: 20260528_01
Create Date: 2026-06-07 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260607_01"
down_revision = "20260528_01"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def upgrade() -> None:
    if not _table_exists("threads"):
        op.create_table(
            "threads",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_threads_id", "threads", ["id"], unique=False)
        op.create_index("ix_threads_user_id", "threads", ["user_id"], unique=False)

    if not _table_exists("messages"):
        op.create_table(
            "messages",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("thread_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("role", sa.String(), nullable=False),
            sa.Column("content", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["thread_id"], ["threads.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_messages_id", "messages", ["id"], unique=False)
        op.create_index("ix_messages_thread_id", "messages", ["thread_id"], unique=False)


def downgrade() -> None:
    if _table_exists("messages"):
        op.drop_index("ix_messages_thread_id", table_name="messages")
        op.drop_index("ix_messages_id", table_name="messages")
        op.drop_table("messages")

    if _table_exists("threads"):
        op.drop_index("ix_threads_user_id", table_name="threads")
        op.drop_index("ix_threads_id", table_name="threads")
        op.drop_table("threads")
