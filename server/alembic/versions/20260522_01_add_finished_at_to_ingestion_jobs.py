"""Add finished_at to ingestion jobs

Revision ID: 20260522_01
Revises: 20260511_02
Create Date: 2026-05-22 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260522_01"
down_revision = "20260511_02"
branch_labels = None
depends_on = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return column_name in {column["name"] for column in inspector.get_columns(table_name)}


def upgrade() -> None:
    if not _column_exists("ingestion_jobs", "finished_at"):
        op.add_column("ingestion_jobs", sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    if _column_exists("ingestion_jobs", "finished_at"):
        op.drop_column("ingestion_jobs", "finished_at")
