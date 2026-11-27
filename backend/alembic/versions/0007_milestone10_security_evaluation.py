"""Milestone 10: account columns and persisted evaluation runs.

Additive migration. No existing table is dropped or rewritten destructively;
existing guest rows keep working and receive the documented defaults.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_milestone10_security_evaluation"
down_revision: Union[str, None] = "0006_agentic_automation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("password_hash", sa.String(length=200), nullable=True))
        batch.add_column(
            sa.Column("role", sa.String(length=16), nullable=False, server_default="guest")
        )
        batch.add_column(
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch.add_column(sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_index("ix_users_email", ["email"])

    op.create_table(
        "evaluation_runs",
        sa.Column("run_id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("suite", sa.String(length=40), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False, server_default="auto"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="running"),
        sa.Column("dataset_name", sa.String(length=80), nullable=False, server_default="synthetic-v1"),
        sa.Column("cases_total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cases_passed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cases_failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cases_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("error", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'partial')",
            name="ck_evaluation_runs_status",
        ),
    )
    op.create_index("ix_evaluation_runs_owner_created", "evaluation_runs", ["user_id", "created_at"])
    op.create_index("ix_evaluation_runs_suite_created", "evaluation_runs", ["suite", "created_at"])

    op.create_table(
        "evaluation_case_results",
        sa.Column("case_id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("case_key", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("expected", sa.JSON(), nullable=False),
        sa.Column("observed", sa.JSON(), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["evaluation_runs.run_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.user_id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "status IN ('passed', 'failed', 'skipped')",
            name="ck_evaluation_cases_status",
        ),
    )
    op.create_index("ix_evaluation_cases_run", "evaluation_case_results", ["run_id", "created_at"])
    op.create_index(
        "ix_evaluation_cases_owner_status", "evaluation_case_results", ["user_id", "status"]
    )


def downgrade() -> None:
    op.drop_index("ix_evaluation_cases_owner_status", table_name="evaluation_case_results")
    op.drop_index("ix_evaluation_cases_run", table_name="evaluation_case_results")
    op.drop_table("evaluation_case_results")
    op.drop_index("ix_evaluation_runs_suite_created", table_name="evaluation_runs")
    op.drop_index("ix_evaluation_runs_owner_created", table_name="evaluation_runs")
    op.drop_table("evaluation_runs")
    with op.batch_alter_table("users") as batch:
        batch.drop_index("ix_users_email")
        batch.drop_column("last_login_at")
        batch.drop_column("is_active")
        batch.drop_column("role")
        batch.drop_column("password_hash")
