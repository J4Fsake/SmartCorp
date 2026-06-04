"""Phase 2 foundation: versioning, ingestion state, provenance access metadata

Revision ID: 20260511_01
Revises: 20260507_01
Create Date: 2026-05-11 00:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260511_01"
down_revision = "20260507_01"
branch_labels = None
depends_on = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return column_name in {column["name"] for column in inspector.get_columns(table_name)}


def _index_exists(table_name: str, index_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return index_name in {index["name"] for index in inspector.get_indexes(table_name)}


def _constraint_exists(table_name: str, constraint_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return constraint_name in {c["name"] for c in inspector.get_check_constraints(table_name)}


def _fk_exists(table_name: str, fk_name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return fk_name in {fk["name"] for fk in inspector.get_foreign_keys(table_name)}


def upgrade() -> None:
    if not _column_exists("documents", "version_state"):
        op.add_column("documents", sa.Column("version_state", sa.String(), nullable=False, server_default="active"))
    if not _column_exists("documents", "version_number"):
        op.add_column("documents", sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"))
    if not _column_exists("documents", "root_document_id"):
        op.add_column("documents", sa.Column("root_document_id", postgresql.UUID(as_uuid=True), nullable=True))
    if not _column_exists("documents", "is_active_version"):
        op.add_column("documents", sa.Column("is_active_version", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    if not _column_exists("documents", "archived_at"):
        op.add_column("documents", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    if not _column_exists("documents", "replaced_by_document_id"):
        op.add_column("documents", sa.Column("replaced_by_document_id", postgresql.UUID(as_uuid=True), nullable=True))

    if not _index_exists("documents", "ix_documents_root_document_id"):
        op.create_index("ix_documents_root_document_id", "documents", ["root_document_id"], unique=False)
    if not _index_exists("documents", "ix_documents_replaced_by_document_id"):
        op.create_index("ix_documents_replaced_by_document_id", "documents", ["replaced_by_document_id"], unique=False)

    if not _constraint_exists("documents", "ck_documents_version_state"):
        op.create_check_constraint(
            "ck_documents_version_state",
            "documents",
            "version_state IN ('active', 'archived')",
        )

    if not _column_exists("ingestion_jobs", "resume_from_stage"):
        op.add_column("ingestion_jobs", sa.Column("resume_from_stage", sa.String(), nullable=True))
    if not _column_exists("ingestion_jobs", "last_error_code"):
        op.add_column("ingestion_jobs", sa.Column("last_error_code", sa.String(), nullable=True))
    if not _column_exists("ingestion_jobs", "terminal_failure_reason"):
        op.add_column("ingestion_jobs", sa.Column("terminal_failure_reason", sa.Text(), nullable=True))

    if not _column_exists("ingestion_job_stages", "is_retryable"):
        op.add_column("ingestion_job_stages", sa.Column("is_retryable", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    if not _column_exists("ingestion_job_stages", "error_code"):
        op.add_column("ingestion_job_stages", sa.Column("error_code", sa.String(), nullable=True))

    for table_name in ("document_citations", "document_evidence"):
        if not _column_exists(table_name, "document_version_id"):
            op.add_column(table_name, sa.Column("document_version_id", postgresql.UUID(as_uuid=True), nullable=True))
            op.create_foreign_key(
                f"fk_{table_name}_document_version_id_documents",
                table_name,
                "documents",
                ["document_version_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if not _column_exists(table_name, "char_start_index"):
            op.add_column(table_name, sa.Column("char_start_index", sa.Integer(), nullable=True))
        if not _column_exists(table_name, "char_end_index"):
            op.add_column(table_name, sa.Column("char_end_index", sa.Integer(), nullable=True))

        if not _column_exists(table_name, "owner_id"):
            op.add_column(table_name, sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=True))
        if not _column_exists(table_name, "workspace_id"):
            op.add_column(table_name, sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True))
        if not _column_exists(table_name, "allowed_roles"):
            op.add_column(table_name, sa.Column("allowed_roles", sa.Text(), nullable=True))

        ix_owner = f"ix_{table_name}_owner_id"
        ix_workspace = f"ix_{table_name}_workspace_id"
        if not _index_exists(table_name, ix_owner):
            op.create_index(ix_owner, table_name, ["owner_id"], unique=False)
        if not _index_exists(table_name, ix_workspace):
            op.create_index(ix_workspace, table_name, ["workspace_id"], unique=False)


def downgrade() -> None:
    for table_name in ("document_evidence", "document_citations"):
        ix_workspace = f"ix_{table_name}_workspace_id"
        ix_owner = f"ix_{table_name}_owner_id"
        if _index_exists(table_name, ix_workspace):
            op.drop_index(ix_workspace, table_name=table_name)
        if _index_exists(table_name, ix_owner):
            op.drop_index(ix_owner, table_name=table_name)

        if _column_exists(table_name, "allowed_roles"):
            op.drop_column(table_name, "allowed_roles")
        if _column_exists(table_name, "workspace_id"):
            op.drop_column(table_name, "workspace_id")
        if _column_exists(table_name, "owner_id"):
            op.drop_column(table_name, "owner_id")
        if _column_exists(table_name, "char_end_index"):
            op.drop_column(table_name, "char_end_index")
        if _column_exists(table_name, "char_start_index"):
            op.drop_column(table_name, "char_start_index")
        if _column_exists(table_name, "document_version_id"):
            fk_name = f"fk_{table_name}_document_version_id_documents"
            if _fk_exists(table_name, fk_name):
                op.drop_constraint(fk_name, table_name, type_="foreignkey")
            op.drop_column(table_name, "document_version_id")

    if _column_exists("ingestion_job_stages", "error_code"):
        op.drop_column("ingestion_job_stages", "error_code")
    if _column_exists("ingestion_job_stages", "is_retryable"):
        op.drop_column("ingestion_job_stages", "is_retryable")

    if _column_exists("ingestion_jobs", "terminal_failure_reason"):
        op.drop_column("ingestion_jobs", "terminal_failure_reason")
    if _column_exists("ingestion_jobs", "last_error_code"):
        op.drop_column("ingestion_jobs", "last_error_code")
    if _column_exists("ingestion_jobs", "resume_from_stage"):
        op.drop_column("ingestion_jobs", "resume_from_stage")

    if _constraint_exists("documents", "ck_documents_version_state"):
        op.drop_constraint("ck_documents_version_state", "documents", type_="check")

    if _index_exists("documents", "ix_documents_replaced_by_document_id"):
        op.drop_index("ix_documents_replaced_by_document_id", table_name="documents")
    if _index_exists("documents", "ix_documents_root_document_id"):
        op.drop_index("ix_documents_root_document_id", table_name="documents")

    if _column_exists("documents", "replaced_by_document_id"):
        op.drop_column("documents", "replaced_by_document_id")
    if _column_exists("documents", "archived_at"):
        op.drop_column("documents", "archived_at")
    if _column_exists("documents", "is_active_version"):
        op.drop_column("documents", "is_active_version")
    if _column_exists("documents", "root_document_id"):
        op.drop_column("documents", "root_document_id")
    if _column_exists("documents", "version_number"):
        op.drop_column("documents", "version_number")
    if _column_exists("documents", "version_state"):
        op.drop_column("documents", "version_state")
