"""PostgreSQL visibility check for candidate chunks returned by Haystack/Qdrant."""

from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from vector_rag.models import ChildChunk, Document, DocVersion


async def visible_chunk_ids(
    session: AsyncSession, user_id: str, candidates: list[tuple[UUID, int, UUID]]
) -> set[UUID]:
    """Return candidate IDs still owned by the user and in an active published version.

    Each candidate is (doc_id, version, chunk_id). Apply this check to Qdrant results
    before returning content, because a remote index and PostgreSQL commit independently.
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
