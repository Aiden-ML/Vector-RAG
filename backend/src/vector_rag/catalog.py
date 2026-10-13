"""Manage document versions, original references, and deletion tombstones."""

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .core.db import lock
from .core.errors import VectorError, not_found
from .models import Document, DocVersion, ProcessingJob, RawFile, Source
from .queue import cancel_jobs

VERSION_FIELDS = ("user_id", "doc_id", "version")


async def get_source(
    session: AsyncSession, user_id: str, source_id: UUID, *, write: bool = False
) -> Source:
    """Load an owned source, optionally serializing operations on its lifecycle."""
    statement = select(Source).where(
        Source.id == source_id, Source.user_id == user_id, Source.is_deleted.is_(False)
    )
    source = await session.scalar(statement.with_for_update() if write else statement)
    if source is None:
        raise not_found()
    return source


async def get_document(session: AsyncSession, user_id: str, doc_id: UUID) -> Document:
    """Load an owned document, including its deletion tombstone."""
    document = await session.get(Document, (doc_id, user_id))
    if document is None:
        raise not_found()
    return document


async def get_version(
    session: AsyncSession, user_id: str, doc_id: UUID, version: int
) -> DocVersion:
    """Load an owned version by composite identity."""
    item = await session.get(DocVersion, (user_id, doc_id, version))
    if item is None:
        raise not_found()
    return item


async def remember_original(session: AsyncSession, user_id: str, digest: str, size: int) -> None:
    """Record an immutable object idempotently in the caller's transaction."""
    await session.execute(
        insert(RawFile)
        .values(user_id=user_id, sha256=digest, size_bytes=size)
        .on_conflict_do_nothing()
    )


async def queue_version(
    session: AsyncSession,
    source: Source,
    path: str,
    digest: str,
    size: int,
    *,
    deduplicate: bool,
    provenance: dict | None = None,
    allow_revive: bool = False,
) -> tuple[Document, DocVersion, ProcessingJob | None]:
    """Atomically allocate a version and pending job, or return an exact repeat."""
    await lock(session, "path", source.user_id, source.id, path)
    document = await session.scalar(
        select(Document).where(
            Document.user_id == source.user_id,
            Document.source_id == source.id,
            Document.file_path == path,
        )
    )
    if document is None:
        document = Document(user_id=source.user_id, source_id=source.id, file_path=path)
        session.add(document)
        await session.flush()
    await lock(session, "document", source.user_id, document.id)
    await session.refresh(document)
    revived = False
    if document.deleted_at is not None:
        if not allow_revive:
            raise VectorError("document_deleted", "The document has been deleted", 409)
        document.deleted_at = None
        document.active_version = None
        revived = True
        await cancel_jobs(
            session,
            source.user_id,
            ProcessingJob.doc_id == document.id,
            ProcessingJob.kind == "delete",
            ProcessingJob.version.is_(None),
        )
        stale_versions = await session.scalars(
            select(DocVersion.version).where(
                DocVersion.user_id == source.user_id,
                DocVersion.doc_id == document.id,
                DocVersion.status == "deleted",
                DocVersion.chunk_count > 0,
            )
        )
        for stale_version in stale_versions:
            session.add(
                ProcessingJob(
                    user_id=source.user_id,
                    doc_id=document.id,
                    version=stale_version,
                    kind="delete",
                )
            )
    if deduplicate and not revived and document.latest_version:
        latest = await get_version(session, source.user_id, document.id, document.latest_version)
        if latest.raw_sha256 == digest:
            return document, latest, None
    await remember_original(session, source.user_id, digest, size)
    document.latest_version += 1
    version = DocVersion(
        user_id=source.user_id,
        doc_id=document.id,
        version=document.latest_version,
        raw_sha256=digest,
        provenance=provenance or {},
    )
    session.add(version)
    await session.flush()
    job = ProcessingJob(
        user_id=source.user_id, doc_id=document.id, version=version.version, kind="index"
    )
    session.add(job)
    await session.flush()
    return document, version, job


async def tombstone(session: AsyncSession, user_id: str, doc_id: UUID) -> ProcessingJob | None:
    """Commit visibility removal before an independent job clears Qdrant."""
    await lock(session, "document", user_id, doc_id)
    document = await get_document(session, user_id, doc_id)
    await session.refresh(document)
    if document.deleted_at is not None:
        return None
    document.deleted_at = await session.scalar(select(func.clock_timestamp()))
    document.active_version = None
    await cancel_jobs(session, user_id, ProcessingJob.doc_id == doc_id)
    await session.execute(
        update(DocVersion)
        .where(DocVersion.user_id == user_id, DocVersion.doc_id == doc_id)
        .values(status="deleted")
    )
    job = ProcessingJob(user_id=user_id, doc_id=doc_id, kind="delete")
    session.add(job)
    await session.flush()
    return job
