"""增加可追溯图关系和不可变评测数据集。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "rag_relationships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.String(128), primary_key=True),
        sa.Column(
            "created_at", TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("entity_key", sa.String(160), nullable=False),
        sa.Column("related_key", sa.String(160), nullable=False),
        sa.Column("relation", sa.String(64), nullable=False),
        sa.Column("doc_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("chunk_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id", "doc_id", "version", "chunk_id"],
            [
                "child_chunks.user_id",
                "child_chunks.doc_id",
                "child_chunks.version",
                "child_chunks.id",
            ],
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("user_id", "entity_key", "related_key", "relation", "chunk_id"),
    )
    op.create_table(
        "vector_eval_datasets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.String(128), primary_key=True),
        sa.Column(
            "created_at", TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("target", sa.String(16), nullable=False),
        sa.Column("cases", JSONB(), nullable=False),
    )
    op.add_column("vector_eval_runs", sa.Column("dataset_id", sa.Uuid()))
    op.create_foreign_key(
        "fk_eval_run_dataset",
        "vector_eval_runs",
        "vector_eval_datasets",
        ["dataset_id", "user_id"],
        ["id", "user_id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_eval_run_dataset", "vector_eval_runs", type_="foreignkey")
    op.drop_column("vector_eval_runs", "dataset_id")
    op.drop_table("vector_eval_datasets")
    op.drop_table("rag_relationships")
