"""Add ingestion jobs and job stages

Revision ID: 20260505_02
Revises: 20260505_01
Create Date: 2026-05-05 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260505_02"
down_revision = "20260505_01"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return table_name in inspector.get_table_names()


def upgrade() -> None:
    if not _table_exists("ingestion_jobs"):
        op.create_table(
            "ingestion_jobs",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("correlation_id", sa.String(), nullable=False),
            sa.Column("status", sa.String(), server_default="queued", nullable=False),
            sa.Column("current_stage", sa.String(), nullable=True),
            sa.Column("stage_order", sa.Integer(), server_default="0", nullable=False),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.ForeignKeyConstraint(["document_id"], ["documents.id"], name="fk_ingestion_jobs_document_id", ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("correlation_id", name="uq_ingestion_jobs_correlation_id"),
        )
        op.create_index("ix_ingestion_jobs_document_id", "ingestion_jobs", ["document_id"], unique=False)
        op.create_index("ix_ingestion_jobs_status", "ingestion_jobs", ["status"], unique=False)
        op.create_index("ix_ingestion_jobs_correlation_id", "ingestion_jobs", ["correlation_id"], unique=False)
        op.create_index("ix_ingestion_jobs_document_status", "ingestion_jobs", ["document_id", "status"], unique=False)
        op.create_index("ix_ingestion_jobs_document_stage", "ingestion_jobs", ["document_id", "current_stage"], unique=False)

    if not _table_exists("ingestion_job_stages"):
        op.create_table(
            "ingestion_job_stages",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("stage_name", sa.String(), nullable=False),
            sa.Column("status", sa.String(), server_default="pending", nullable=False),
            sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("duration_ms", sa.Integer(), nullable=True),
            sa.Column("output_json", sa.Text(), nullable=True),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=True),
            sa.ForeignKeyConstraint(["job_id"], ["ingestion_jobs.id"], name="fk_ingestion_job_stages_job_id", ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_ingestion_job_stages_job_id", "ingestion_job_stages", ["job_id"], unique=False)
        op.create_index("ix_ingestion_job_stages_job_stage", "ingestion_job_stages", ["job_id", "stage_name"], unique=False)
        op.create_index("ix_ingestion_job_stages_job_status", "ingestion_job_stages", ["job_id", "status"], unique=False)


def downgrade() -> None:
    if _table_exists("ingestion_job_stages"):
        op.drop_index("ix_ingestion_job_stages_job_status", table_name="ingestion_job_stages")
        op.drop_index("ix_ingestion_job_stages_job_stage", table_name="ingestion_job_stages")
        op.drop_index("ix_ingestion_job_stages_job_id", table_name="ingestion_job_stages")
        op.drop_table("ingestion_job_stages")

    if _table_exists("ingestion_jobs"):
        op.drop_index("ix_ingestion_jobs_document_stage", table_name="ingestion_jobs")
        op.drop_index("ix_ingestion_jobs_document_status", table_name="ingestion_jobs")
        op.drop_index("ix_ingestion_jobs_correlation_id", table_name="ingestion_jobs")
        op.drop_index("ix_ingestion_jobs_status", table_name="ingestion_jobs")
        op.drop_index("ix_ingestion_jobs_document_id", table_name="ingestion_jobs")
        op.drop_table("ingestion_jobs")
