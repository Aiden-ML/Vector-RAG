"""Create vector_traces and vector_eval_runs tables and allow eval_run jobs."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add full-link telemetry traces, Ragas evaluation runs, and eval_run queue kind."""
    op.drop_constraint("ck_processing_jobs_kind", "processing_jobs", type_="check")
    op.create_check_constraint(
        "ck_processing_jobs_kind",
        "processing_jobs",
        "kind IN ('index','project','delete','sync','memory_extract','agent_task','eval_run')",
    )

    op.create_table(
        "vector_traces",
        sa.Column("otel_trace_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("session_id", sa.String(length=128), nullable=True),
        sa.Column("mode", sa.String(length=32), nullable=True),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("citation_count", sa.Integer(), nullable=False),
        sa.Column("invalid_citation_count", sa.Integer(), nullable=False),
        sa.Column("tool_count", sa.Integer(), nullable=False),
        sa.Column(
            "spans",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "scores",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", "user_id"),
    )
    op.create_index(
        "ix_vector_traces_owner_recent",
        "vector_traces",
        ["user_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_vector_traces_owner_kind",
        "vector_traces",
        ["user_id", "kind"],
        unique=False,
    )

    op.create_table(
        "vector_eval_runs",
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("target", sa.String(length=32), nullable=False),
        sa.Column("doc_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("passed_count", sa.Integer(), nullable=False),
        sa.Column("gate_passed", sa.Boolean(), nullable=True),
        sa.Column(
            "metrics",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "thresholds",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("gate_decision", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "samples",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("finished_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "target IN ('rag','agent','version_gate')", name="ck_vector_eval_target"
        ),
        sa.CheckConstraint(
            "status IN ('pending','running','succeeded','failed')", name="ck_vector_eval_status"
        ),
        sa.PrimaryKeyConstraint("id", "user_id"),
    )
    op.create_index(
        "ix_vector_eval_runs_owner_recent",
        "vector_eval_runs",
        ["user_id", "created_at", "id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove vector_eval_runs and vector_traces tables and restore processing_jobs kind check."""
    op.drop_index("ix_vector_eval_runs_owner_recent", table_name="vector_eval_runs")
    op.drop_table("vector_eval_runs")
    op.drop_index("ix_vector_traces_owner_kind", table_name="vector_traces")
    op.drop_index("ix_vector_traces_owner_recent", table_name="vector_traces")
    op.drop_table("vector_traces")
    op.drop_constraint("ck_processing_jobs_kind", "processing_jobs", type_="check")
    op.create_check_constraint(
        "ck_processing_jobs_kind",
        "processing_jobs",
        "kind IN ('index','project','delete','sync','memory_extract','agent_task')",
    )
