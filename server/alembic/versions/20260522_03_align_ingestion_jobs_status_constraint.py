"""Align ingestion_jobs status constraint with current model

Revision ID: 20260522_03
Revises: 20260522_02
Create Date: 2026-05-22 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20260522_03"
down_revision = "20260522_02"
branch_labels = None
depends_on = None


def _check_exists(table_name: str, check_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return check_name in {c["name"] for c in inspector.get_check_constraints(table_name)}


def upgrade() -> None:
    if _check_exists("ingestion_jobs", "ck_ingestion_jobs_status"):
        op.drop_constraint("ck_ingestion_jobs_status", "ingestion_jobs", type_="check")

    op.create_check_constraint(
        "ck_ingestion_jobs_status",
        "ingestion_jobs",
        "status IN ('queued', 'running', 'succeeded', 'failed', 'retrying')",
    )


def downgrade() -> None:
    if _check_exists("ingestion_jobs", "ck_ingestion_jobs_status"):
        op.drop_constraint("ck_ingestion_jobs_status", "ingestion_jobs", type_="check")

    op.create_check_constraint(
        "ck_ingestion_jobs_status",
        "ingestion_jobs",
        "status IN ('pending', 'processing', 'completed', 'failed')",
    )
