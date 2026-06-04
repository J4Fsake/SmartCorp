"""Phase 2 hardening: ingestion constraints and default policy cleanup

Revision ID: 20260511_02
Revises: 20260511_01
Create Date: 2026-05-11 01:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260511_02"
down_revision = "20260511_01"
branch_labels = None
depends_on = None


def _check_exists(table_name: str, check_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return check_name in {c["name"] for c in inspector.get_check_constraints(table_name)}


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return column_name in {column["name"] for column in inspector.get_columns(table_name)}


def upgrade() -> None:
    # Temporary defaults were used in the previous migration for rollout safety.
    # In this hardening step, remove non-invariant runtime/state defaults.
    op.alter_column("ingestion_job_stages", "is_retryable", server_default=None)
    op.alter_column("ingestion_job_stages", "attempt", server_default=None)
    op.alter_column("ingestion_jobs", "stage_order", server_default=None)

    if not _check_exists("ingestion_jobs", "ck_ingestion_jobs_status"):
        op.create_check_constraint(
            "ck_ingestion_jobs_status",
            "ingestion_jobs",
            "status IN ('pending', 'processing', 'completed', 'failed')",
        )
    if not _check_exists("ingestion_jobs", "ck_ingestion_jobs_stage_order_non_negative"):
        op.create_check_constraint(
            "ck_ingestion_jobs_stage_order_non_negative",
            "ingestion_jobs",
            "stage_order >= 0",
        )

    if not _check_exists("ingestion_job_stages", "ck_ingestion_job_stages_status"):
        op.create_check_constraint(
            "ck_ingestion_job_stages_status",
            "ingestion_job_stages",
            "status IN ('pending', 'processing', 'completed', 'failed')",
        )
    if not _check_exists("ingestion_job_stages", "ck_ingestion_job_stages_attempt_non_negative"):
        op.create_check_constraint(
            "ck_ingestion_job_stages_attempt_non_negative",
            "ingestion_job_stages",
            "attempt >= 0",
        )
    if not _check_exists("ingestion_job_stages", "ck_ingestion_job_stages_duration_non_negative"):
        op.create_check_constraint(
            "ck_ingestion_job_stages_duration_non_negative",
            "ingestion_job_stages",
            "duration_ms IS NULL OR duration_ms >= 0",
        )


def downgrade() -> None:
    if _check_exists("ingestion_job_stages", "ck_ingestion_job_stages_duration_non_negative"):
        op.drop_constraint("ck_ingestion_job_stages_duration_non_negative", "ingestion_job_stages", type_="check")
    if _check_exists("ingestion_job_stages", "ck_ingestion_job_stages_attempt_non_negative"):
        op.drop_constraint("ck_ingestion_job_stages_attempt_non_negative", "ingestion_job_stages", type_="check")
    if _check_exists("ingestion_job_stages", "ck_ingestion_job_stages_status"):
        op.drop_constraint("ck_ingestion_job_stages_status", "ingestion_job_stages", type_="check")

    if _check_exists("ingestion_jobs", "ck_ingestion_jobs_stage_order_non_negative"):
        op.drop_constraint("ck_ingestion_jobs_stage_order_non_negative", "ingestion_jobs", type_="check")
    if _check_exists("ingestion_jobs", "ck_ingestion_jobs_status"):
        op.drop_constraint("ck_ingestion_jobs_status", "ingestion_jobs", type_="check")

    if _column_exists("ingestion_jobs", "stage_order"):
        op.alter_column("ingestion_jobs", "stage_order", server_default="0")
    if _column_exists("ingestion_job_stages", "attempt"):
        op.alter_column("ingestion_job_stages", "attempt", server_default="0")
    if _column_exists("ingestion_job_stages", "is_retryable"):
        op.alter_column("ingestion_job_stages", "is_retryable", server_default=sa.text("false"))
