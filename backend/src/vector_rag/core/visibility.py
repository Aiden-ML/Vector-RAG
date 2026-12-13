"""在 PostgreSQL 核验检索候选块当前是否可见。"""

from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from vector_rag.models import ChildChunk, Document, DocVersion


async def visible_chunk_ids(
    session: AsyncSession, user_id: str, candidates: list[tuple[UUID, int, UUID]]
) -> set[UUID]:
    """返回仍属于当前账户且位于活动发布版本的候选块 ID。

    每个候选包含 doc_id、version 和 chunk_id。远端索引和 PostgreSQL 独立提交，
    因此返回文本前要重新校验。
    """
    if not candidates:
        return set()
    rows = await session.scalars(
        select(ChildChunk.id)
        .join(
            Document,
            (Document.user_id == ChildChunk.user_id)
            & (Document.id == ChildChunk.doc_id)
            & (Document.active_version == ChildChunk.version),
        )
        .join(
            DocVersion,
            (DocVersion.user_id == ChildChunk.user_id)
            & (DocVersion.doc_id == ChildChunk.doc_id)
            & (DocVersion.version == ChildChunk.version),
        )
        .where(
            ChildChunk.user_id == user_id,
            Document.deleted_at.is_(None),
            DocVersion.status == "published",
            tuple_(ChildChunk.doc_id, ChildChunk.version, ChildChunk.id).in_(candidates),
        )
    )
    return set(rows)
