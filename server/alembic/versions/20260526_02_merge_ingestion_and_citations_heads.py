"""Merge ingestion_jobs and document_citations heads

Revision ID: 20260526_02
Revises: 20260522_03, 20260526_01
Create Date: 2026-05-26 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20260526_02"
down_revision = ("20260522_03", "20260526_01")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
