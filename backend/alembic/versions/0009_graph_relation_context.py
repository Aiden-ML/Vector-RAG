"""为关系保存实体类型、出处和限定条件。"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rag_relationships",
        sa.Column(
            "related_aliases",
            postgresql.ARRAY(sa.String(160)),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
    )
    op.add_column("rag_relationships", sa.Column("entity_type", sa.String(40)))
    op.add_column("rag_relationships", sa.Column("related_type", sa.String(40)))
    op.add_column("rag_relationships", sa.Column("evidence_quote", sa.Text()))
    op.add_column("rag_relationships", sa.Column("polarity", sa.String(16)))
    op.add_column(
        "rag_relationships",
        sa.Column(
            "qualifiers", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
    )
    op.create_index(
        "ix_rag_relationships_owner_target", "rag_relationships", ["user_id", "related_key"]
    )


def downgrade() -> None:
    op.drop_index("ix_rag_relationships_owner_target", table_name="rag_relationships")
    for column in (
        "qualifiers",
        "polarity",
        "evidence_quote",
        "related_type",
        "entity_type",
        "related_aliases",
    ):
        op.drop_column("rag_relationships", column)
