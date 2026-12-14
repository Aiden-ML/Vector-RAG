"""PostgreSQL 中的资产、血缘、任务、暂存和审计数据模型。"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

VERSION_STATES = ("pending", "processing", "evaluating", "published", "failed", "deleted")


class Base(DeclarativeBase):
    """Vector 自有表的 Alembic 元数据。"""

    type_annotation_map = {datetime: TIMESTAMP(timezone=True)}


class Owned:
    """对外暴露的资产标识都以所有者为作用域。"""

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)


class Created:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Source(Owned, Created, Base):
    __tablename__ = "sources"
    __table_args__ = (CheckConstraint("kind IN ('file','code','database')"),)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))
    config: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    is_deleted: Mapped[bool] = mapped_column(default=False, server_default="false")


class RawFile(Created, Base):
    __tablename__ = "raw_files"
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)


class DBConnection(Owned, Created, Base):
    __tablename__ = "db_connections"
    name: Mapped[str] = mapped_column(String(200))
    dialect: Mapped[str] = mapped_column(String(16))
    encrypted_dsn: Mapped[bytes] = mapped_column(LargeBinary)
    tables: Mapped[list] = mapped_column(JSONB)
    governance: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    schema_cache: Mapped[list | None] = mapped_column(JSONB)
    checked_at: Mapped[datetime | None]
    health: Mapped[str] = mapped_column(String(16), default="unchecked")
    is_deleted: Mapped[bool] = mapped_column(default=False, server_default="false")
    revision: Mapped[int] = mapped_column(default=1)


class Document(Owned, Created, Base):
    __tablename__ = "documents"
    __table_args__ = (
        ForeignKeyConstraint(["source_id", "user_id"], ["sources.id", "sources.user_id"]),
        UniqueConstraint("user_id", "source_id", "file_path"),
        Index("ix_documents_owner_listing", "user_id", "created_at", "id"),
    )
    source_id: Mapped[UUID]
    file_path: Mapped[str] = mapped_column(String(500))
    latest_version: Mapped[int] = mapped_column(default=0)
    active_version: Mapped[int | None]
    deleted_at: Mapped[datetime | None]


class DocVersion(Created, Base):
    __tablename__ = "doc_versions"
    __table_args__ = (
        ForeignKeyConstraint(["doc_id", "user_id"], ["documents.id", "documents.user_id"]),
        ForeignKeyConstraint(["raw_sha256", "user_id"], ["raw_files.sha256", "raw_files.user_id"]),
        CheckConstraint(
            "status IN ('pending','processing','evaluating','published','failed','deleted')"
        ),
        Index("ix_doc_versions_owner_status", "user_id", "status"),
    )
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    doc_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    raw_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    chunk_count: Mapped[int] = mapped_column(default=0)
    skipped_chunks: Mapped[int] = mapped_column(default=0)
    embedding_ms: Mapped[int] = mapped_column(default=0)
    embedding_profile: Mapped[str | None] = mapped_column(String(64))
    published_at: Mapped[datetime | None]
    provenance: Mapped[dict] = mapped_column(JSONB, default=dict)


def version_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["user_id", "doc_id", "version"],
        ["doc_versions.user_id", "doc_versions.doc_id", "doc_versions.version"],
    )


class VersionChild:
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    doc_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)


class CleanReport(VersionChild, Created, Base):
    __tablename__ = "clean_reports"
    __table_args__ = (version_fk(),)
    report: Mapped[dict] = mapped_column(JSONB)


class ParentChunk(VersionChild, Base):
    __tablename__ = "parent_chunks"
    __table_args__ = (version_fk(),)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    locator: Mapped[dict] = mapped_column(JSONB)


class ChildChunk(VersionChild, Base):
    __tablename__ = "child_chunks"
    id: Mapped[UUID] = mapped_column(primary_key=True)
    parent_id: Mapped[UUID]
    position: Mapped[int]
    content_hash: Mapped[str] = mapped_column(String(64))
    locator: Mapped[dict] = mapped_column(JSONB)
    __table_args__ = (
        version_fk(),
        ForeignKeyConstraint(
            ["user_id", "doc_id", "version", "parent_id"],
            [
                "parent_chunks.user_id",
                "parent_chunks.doc_id",
                "parent_chunks.version",
                "parent_chunks.id",
            ],
        ),
        UniqueConstraint("user_id", "doc_id", "version", "position"),
    )


class RagRelationship(Owned, Created, Base):
    """记录实体之间的关系，以及证明该关系的活动切片。"""

    __tablename__ = "rag_relationships"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "doc_id", "version", "chunk_id"],
            [
                "child_chunks.user_id",
                "child_chunks.doc_id",
                "child_chunks.version",
                "child_chunks.id",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint("user_id", "entity_key", "related_key", "relation", "chunk_id"),
        Index("ix_rag_relationships_owner_chunk", "user_id", "chunk_id"),
        Index("ix_rag_relationships_owner_target", "user_id", "related_key"),
    )
    entity_key: Mapped[str] = mapped_column(String(160))
    related_key: Mapped[str] = mapped_column(String(160))
    relation: Mapped[str] = mapped_column(String(64))
    entity_aliases: Mapped[list[str]] = mapped_column(
        ARRAY(String(160)), server_default=text("'{}'"), default=list
    )
    related_aliases: Mapped[list[str]] = mapped_column(
        ARRAY(String(160)), server_default=text("'{}'"), default=list
    )
    entity_type: Mapped[str | None] = mapped_column(String(40))
    related_type: Mapped[str | None] = mapped_column(String(40))
    evidence_quote: Mapped[str | None] = mapped_column(Text)
    polarity: Mapped[str | None] = mapped_column(String(16))
    qualifiers: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    doc_id: Mapped[UUID]
    version: Mapped[int]
    chunk_id: Mapped[UUID]


class VectorEvalDataset(Owned, Created, Base):
    """为可重复运行的评测保存一份不可变样本。"""

    __tablename__ = "vector_eval_datasets"
    name: Mapped[str] = mapped_column(String(200))
    target: Mapped[str] = mapped_column(String(16))
    cases: Mapped[list] = mapped_column(JSONB)


class ProcessingJob(Owned, Created, Base):
    __tablename__ = "processing_jobs"
    __table_args__ = (
        version_fk(),
        ForeignKeyConstraint(
            ["connection_id", "user_id"], ["db_connections.id", "db_connections.user_id"]
        ),
        ForeignKeyConstraint(["doc_id", "user_id"], ["documents.id", "documents.user_id"]),
        ForeignKeyConstraint(["source_id", "user_id"], ["sources.id", "sources.user_id"]),
        CheckConstraint(
            "kind IN ('index','project','delete','sync','memory_extract','agent_task','eval_run')",
            name="ck_processing_jobs_kind",
        ),
        CheckConstraint("status IN ('pending','running','succeeded','failed','cancelled')"),
        Index("ix_processing_jobs_claim", "status", "available_at", "lease_expires_at"),
        Index("ix_processing_jobs_owner", "user_id", "created_at", "id"),
    )
    kind: Mapped[str] = mapped_column(String(16))
    doc_id: Mapped[UUID | None]
    version: Mapped[int | None]
    connection_id: Mapped[UUID | None]
    source_id: Mapped[UUID | None]
    table_name: Mapped[str | None] = mapped_column(String(260))
    reconcile_deleted: Mapped[bool] = mapped_column(default=False, server_default="false")
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    fencing_token: Mapped[int] = mapped_column(default=0)
    available_at: Mapped[datetime] = mapped_column(server_default=func.now())
    lease_expires_at: Mapped[datetime | None]
    error_code: Mapped[str | None] = mapped_column(String(64))
    finished_at: Mapped[datetime | None]


class StagedRow(Base):
    __tablename__ = "staged_rows"
    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "user_id"], ["db_connections.id", "db_connections.user_id"]
        ),
        ForeignKeyConstraint(["source_id", "user_id"], ["sources.id", "sources.user_id"]),
        ForeignKeyConstraint(["raw_sha256", "user_id"], ["raw_files.sha256", "raw_files.user_id"]),
        Index(
            "ix_staged_rows_index_batch",
            "user_id",
            "connection_id",
            "table_name",
            "source_id",
            "index_batch",
        ),
    )
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    connection_id: Mapped[UUID] = mapped_column(primary_key=True)
    table_name: Mapped[str] = mapped_column(String(260), primary_key=True)
    source_id: Mapped[UUID] = mapped_column(primary_key=True)
    row_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    raw_sha256: Mapped[str] = mapped_column(String(64))
    data: Mapped[dict] = mapped_column(JSONB)
    index_batch: Mapped[int | None]
    is_deleted: Mapped[bool] = mapped_column(default=False)


class Watermark(Base):
    __tablename__ = "watermarks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "user_id"], ["db_connections.id", "db_connections.user_id"]
        ),
        ForeignKeyConstraint(["source_id", "user_id"], ["sources.id", "sources.user_id"]),
    )
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    connection_id: Mapped[UUID] = mapped_column(primary_key=True)
    table_name: Mapped[str] = mapped_column(String(260), primary_key=True)
    source_id: Mapped[UUID] = mapped_column(primary_key=True)
    value: Mapped[Any | None] = mapped_column(JSONB)
    revision: Mapped[int]


class SQLAudit(Owned, Created, Base):
    __tablename__ = "sql_audit_logs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["connection_id", "user_id"], ["db_connections.id", "db_connections.user_id"]
        ),
        Index("ix_sql_audit_owner_recent", "user_id", "created_at"),
    )
    connection_id: Mapped[UUID]
    sql: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    duration_ms: Mapped[int]
    row_count: Mapped[int]


class VectorTrace(Owned, Created, Base):
    """完整运行轨迹，包含子步骤、词元用量和回答质量评分。"""

    __tablename__ = "vector_traces"
    __table_args__ = (
        Index("ix_vector_traces_owner_recent", "user_id", "created_at", "id"),
        Index("ix_vector_traces_owner_kind", "user_id", "kind"),
    )
    otel_trace_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))
    session_id: Mapped[str | None] = mapped_column(String(128))
    mode: Mapped[str | None] = mapped_column(String(32))
    query: Mapped[str] = mapped_column(Text)
    latency_ms: Mapped[int] = mapped_column(default=0)
    prompt_tokens: Mapped[int] = mapped_column(default=0)
    completion_tokens: Mapped[int] = mapped_column(default=0)
    total_tokens: Mapped[int] = mapped_column(default=0)
    citation_count: Mapped[int] = mapped_column(default=0)
    invalid_citation_count: Mapped[int] = mapped_column(default=0)
    tool_count: Mapped[int] = mapped_column(default=0)
    spans: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    scores: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    warnings: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))


class VectorEvalRun(Owned, Created, Base):
    """已保存的评测运行和可选的文档版本发布决定。"""

    __tablename__ = "vector_eval_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "user_id"],
            ["vector_eval_datasets.id", "vector_eval_datasets.user_id"],
            name="fk_eval_run_dataset",
        ),
        CheckConstraint("target IN ('rag','agent','version_gate')", name="ck_vector_eval_target"),
        CheckConstraint(
            "status IN ('pending','running','succeeded','failed')", name="ck_vector_eval_status"
        ),
        Index("ix_vector_eval_runs_owner_recent", "user_id", "created_at", "id"),
    )
    name: Mapped[str] = mapped_column(String(200))
    dataset_id: Mapped[UUID | None]
    target: Mapped[str] = mapped_column(String(32))
    doc_id: Mapped[UUID | None]
    version: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(16), default="pending")
    sample_count: Mapped[int] = mapped_column(default=0)
    passed_count: Mapped[int] = mapped_column(default=0)
    gate_passed: Mapped[bool | None]
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    thresholds: Mapped[dict] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )
    gate_decision: Mapped[dict | None] = mapped_column(JSONB)
    phoenix: Mapped[dict | None] = mapped_column(JSONB)
    samples: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    finished_at: Mapped[datetime | None]


class UserModel(Owned, Created, Base):
    """按所有者隔离的模型配置，API 密钥使用 Fernet 加密。"""

    __tablename__ = "user_models"
    __table_args__ = (
        CheckConstraint(
            "protocol IN ('openai','anthropic','google','ollama')", name="ck_user_models_protocol"
        ),
        Index("ix_user_models_owner", "user_id", "created_at"),
    )
    name: Mapped[str] = mapped_column(String(200))
    provider_id: Mapped[str] = mapped_column(String(64))
    protocol: Mapped[str] = mapped_column(String(32), default="openai")
    model_id: Mapped[str] = mapped_column(String(200))
    base_url: Mapped[str] = mapped_column(String(500))
    encrypted_api_key: Mapped[bytes] = mapped_column(LargeBinary, default=b"")
    api_key_hint: Mapped[str | None] = mapped_column(String(32))
    is_default: Mapped[bool] = mapped_column(default=False, server_default="false")
    extra: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))


class AssetPermission(Owned, Created, Base):
    """按所有者隔离的项目、子智能体和角色权限矩阵。"""

    __tablename__ = "asset_permissions"
    __table_args__ = (
        CheckConstraint(
            "asset_type IN ('source','db_connection','db_table')",
            name="ck_asset_permissions_type",
        ),
        UniqueConstraint(
            "user_id", "asset_type", "asset_id", name="uq_asset_permissions_owner_asset"
        ),
        Index("ix_asset_permissions_owner", "user_id", "asset_type"),
    )
    asset_type: Mapped[str] = mapped_column(String(32))
    asset_id: Mapped[str] = mapped_column(String(260))
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    allowed_projects: Mapped[list] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    allowed_subagents: Mapped[list] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    allowed_roles: Mapped[list] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class UserAccount(Created, Base):
    """用于签发 Vector HS256 令牌的用户凭据。"""

    __tablename__ = "user_accounts"
    __table_args__ = (UniqueConstraint("email", name="uq_user_accounts_email"),)
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    email: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))
