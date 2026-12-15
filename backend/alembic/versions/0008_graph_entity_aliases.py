"""为图检索登记可溯源的实体别名。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rag_relationships",
        sa.Column(
            "entity_aliases", ARRAY(sa.String(160)), nullable=False, server_default=sa.text("'{}'")
        ),
    )
    op.create_index(
        "ix_rag_relationships_owner_chunk", "rag_relationships", ["user_id", "chunk_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_rag_relationships_owner_chunk", table_name="rag_relationships")
    op.drop_column("rag_relationships", "entity_aliases")
