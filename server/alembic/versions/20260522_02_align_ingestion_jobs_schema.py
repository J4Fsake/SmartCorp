"""Align ingestion_jobs schema with current model defaults

Revision ID: 20260522_02
Revises: 20260522_01
Create Date: 2026-05-22 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20260522_02"
down_revision = "20260522_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "ingestion_jobs",
        "status",
        existing_type=sa.String(),
        server_default="queued",
        existing_nullable=False,
    )
    op.alter_column(
        "ingestion_jobs",
        "created_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
        existing_nullable=True,
    )
    op.alter_column(
        "ingestion_jobs",
        "updated_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.text("now()"),
        existing_nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "ingestion_jobs",
        "updated_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
        server_default=sa.text("now()"),
        existing_nullable=False,
    )
    op.alter_column(
        "ingestion_jobs",
        "created_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
        server_default=sa.text("now()"),
        existing_nullable=False,
    )
    op.alter_column(
        "ingestion_jobs",
        "status",
        existing_type=sa.String(),
        server_default="pending",
        existing_nullable=False,
    )
