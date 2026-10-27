"""Add JSONB payload and memory_extract job kind to processing_jobs queue."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Allow async Vector Agent long-term memory jobs on the shared PG queue."""
    op.add_column(
        "processing_jobs",
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.execute(
        "ALTER TABLE processing_jobs DROP CONSTRAINT IF EXISTS processing_jobs_kind_check"
    )
    op.create_check_constraint(
        "ck_processing_jobs_kind",
        "processing_jobs",
        "kind IN ('index','project','delete','sync','memory_extract','agent_task')",
    )


def downgrade() -> None:
    """Restore original processing_jobs kind check and remove payload."""
    op.drop_constraint("ck_processing_jobs_kind", "processing_jobs", type_="check")
    op.create_check_constraint(
        "processing_jobs_kind_check",
        "processing_jobs",
        "kind IN ('index','project','delete','sync')",
    )
    op.drop_column("processing_jobs", "payload")
