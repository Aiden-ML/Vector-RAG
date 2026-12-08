"""Store stable batch membership and deletion reconciliation requests."""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add batch sync fields without rewriting existing row-based documents."""
    op.add_column(
        "processing_jobs",
        sa.Column("reconcile_deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("staged_rows", sa.Column("index_batch", sa.Integer(), nullable=True))
    op.create_index(
        "ix_staged_rows_index_batch",
        "staged_rows",
        ["user_id", "connection_id", "table_name", "source_id", "index_batch"],
    )


def downgrade() -> None:
    """Remove batch-specific state."""
    op.drop_index("ix_staged_rows_index_batch", table_name="staged_rows")
    op.drop_column("staged_rows", "index_batch")
    op.drop_column("processing_jobs", "reconcile_deleted")
