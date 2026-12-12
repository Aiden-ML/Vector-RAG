"""Track Phoenix experiment and dataset versions on queued Vector evaluations."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("vector_eval_runs", sa.Column("phoenix", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("vector_eval_runs", "phoenix")
