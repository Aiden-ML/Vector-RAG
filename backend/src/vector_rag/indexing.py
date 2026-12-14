"""清洗并索引文档版本，将可见状态投影到 Qdrant。"""

import asyncio
import json
from hashlib import sha256
from time import perf_counter
from uuid import NAMESPACE_URL, UUID, uuid5

from haystack import Document as VectorDocument
from haystack.dataclasses import SparseEmbedding
from sqlalchemy import delete, func, select

from .catalog import get_document, get_source, get_version
from .core.db import lock, locked_session
from .models import ChildChunk, CleanReport, ParentChunk, ProcessingJob, RagRelationship
from .parsing import CODE_LANGUAGES, Parsed, QualityError, parse_original
from .platform import Platform
from .queue import Lease, LeaseLost, complete_failure, fenced, finish


def chunk_id(user_id: str, doc_id: UUID, version: int, chunk_index: int) -> UUID:
    """按文档版本和子块位置生成稳定的 UUIDv5。"""
    return uuid5(
        NAMESPACE_URL,
        json.dumps(["vector", user_id, str(doc_id), version, chunk_index], separators=(",", ":")),
    )


async def index_document(platform: Platform, lease: Lease) -> None:
    """解析文档并写入暂存向量，再在同一事务内安排发布。"""
    identity = (lease.user_id, lease.doc_id, lease.version)
    settings = platform.settings
    async with platform.sessions.begin() as session:
        await lock(session, "document", lease.user_id, lease.doc_id)
        await fenced(session, lease)
        document = await get_document(session, lease.user_id, lease.doc_id)
        if document.deleted_at:
            raise LeaseLost
        version = await get_version(session, *identity)
        version.status = "processing"
        digest = version.raw_sha256
        path = document.file_path
        source_id = document.source_id
        active = (
            await get_version(session, lease.user_id, document.id, document.active_version)
            if document.active_version
            else None
        )
        source = await get_source(session, lease.user_id, source_id)
        source_type = source.kind
        source_config = dict(source.config or {})
        if source_type == "file" and "." + path.rsplit(".", 1)[-1].lower() in CODE_LANGUAGES:
            source_type = "code"

    raw_chunk_size = source_config.get("chunk_size")
    chunk_size = (
        max(256, min(4096, int(raw_chunk_size)))
        if isinstance(raw_chunk_size, (int, float))
        else 1400
    )
    raw_overlap = source_config.get("chunk_overlap")
    chunk_overlap = (
        max(0, min(min(512, chunk_size // 2), int(raw_overlap)))
        if isinstance(raw_overlap, (int, float))
        else min(100, chunk_size // 2)
    )
    raw_min = source_config.get("min_chunk_size")
    min_chunk_size = (
        max(64, min(chunk_size // 2, int(raw_min)))
        if isinstance(raw_min, (int, float))
        else min(240, chunk_size // 2)
    )

    try:
        raw = await asyncio.to_thread(platform.objects.read, lease.user_id, digest)
        parsed = await asyncio.to_thread(
            parse_original,
            raw,
            path,
            settings.max_text_chars,
            settings.max_pdf_pages,
            chunk_size=chunk_size,
            min_chunk_size=min_chunk_size,
            chunk_overlap=chunk_overlap,
        )
    except QualityError as error:
        async with platform.sessions.begin() as session:
            await lock(session, "document", lease.user_id, lease.doc_id)
            job = await fenced(session, lease)
            session.add(
                CleanReport(
                    user_id=lease.user_id,
                    doc_id=lease.doc_id,
                    version=lease.version,
                    report=error.report,
                )
            )
            await complete_failure(
                session,
                job,
                error.code,
                await session.scalar(select(func.clock_timestamp())),
                clean_partial_index=False,
            )
        return

    profile = platform.embedding.profile
    cached = (
        await platform.vectors.previous_vectors(lease.user_id, lease.doc_id, active.version)
        if active and active.embedding_profile == profile
        else {}
    )
    points, parents, children, skipped, embedding_ms = await _build_points(
        platform, lease, parsed, source_id, source_type, cached
    )
    relationships = []
    if settings.graph_extraction_enabled:
        from .rag.extraction import extract_relationships
        from .rag.graph_schema import GraphOntology

        ontology = source_config.get("graph_ontology")
        relationships, parsed.report["graph_extraction"] = await extract_relationships(
            platform.rag.llm,
            points,
            ontology=GraphOntology.model_validate(ontology) if ontology else None,
        )
    graph_points = await platform.graph_entities.prepare(
        platform.embedding, relationships, source_id, source.kind
    )
    for start in range(0, len(points), 64):
        async with locked_session(
            platform.engine, "document", lease.user_id, lease.doc_id
        ) as session:
            async with session.begin():
                document = await get_document(session, lease.user_id, lease.doc_id)
                if document.deleted_at:
                    raise LeaseLost
                await fenced(session, lease, renew_seconds=settings.lease_seconds)
            await platform.vectors.upsert(points[start : start + 64])
    if graph_points:
        async with locked_session(
            platform.engine, "document", lease.user_id, lease.doc_id
        ) as session:
            async with session.begin():
                await fenced(session, lease, renew_seconds=settings.lease_seconds)
            await platform.graph_entities.upsert(graph_points)
    async with platform.sessions.begin() as session:
        await lock(session, "document", lease.user_id, lease.doc_id)
        document = await get_document(session, lease.user_id, lease.doc_id)
        if document.deleted_at:
            raise LeaseLost
        job = await fenced(session, lease)
        version = await get_version(session, *identity)
        version.chunk_count = len(points)
        version.skipped_chunks = skipped
        version.embedding_ms = embedding_ms
        version.embedding_profile = profile
        session.add(
            CleanReport(
                user_id=lease.user_id,
                doc_id=lease.doc_id,
                version=lease.version,
                report=parsed.report,
            )
        )
        session.add_all(parents)
        await session.flush()
        session.add_all(children)
        if relationships:
            await session.flush()
            session.add_all(relationships)
        if settings.evaluation_enabled:
            version.status = "evaluating"
        else:
            session.add(
                ProcessingJob(
                    user_id=lease.user_id,
                    doc_id=lease.doc_id,
                    version=lease.version,
                    kind="project",
                )
            )
        await finish(session, job)


async def _build_points(
    platform: Platform,
    lease: Lease,
    parsed: Parsed,
    source_id: UUID,
    source_type: str,
    previous: dict[str, list[float]],
):
    parents, children, candidates = [], [], []
    missing = {}
    identity = {"user_id": lease.user_id, "doc_id": lease.doc_id, "version": lease.version}
    for parent_index, (parent, blocks) in enumerate(parsed.parents):
        parent_id = chunk_id(lease.user_id, lease.doc_id, lease.version, -parent_index - 1)
        parents.append(
            ParentChunk(
                **identity,
                id=parent_id,
                content=parent.text,
                locator=parent.locator.as_payload(),
            )
        )
        for block in blocks:
            position = len(children)
            child_id = chunk_id(lease.user_id, lease.doc_id, lease.version, position)
            digest = sha256(block.text.encode()).hexdigest()
            children.append(
                ChildChunk(
                    **identity,
                    id=child_id,
                    parent_id=parent_id,
                    position=position,
                    content_hash=digest,
                    locator=block.locator.as_payload(),
                )
            )
            if digest not in previous:
                missing.setdefault(digest, block.text)
            candidates.append((block.text, child_id, parent_id, digest, block.locator.as_payload()))

    start = perf_counter()
    encoded = await platform.embedding.embed(list(missing.values()))
    embedding_ms = round(1000 * (perf_counter() - start))
    dense = {**previous, **dict(zip(missing, encoded, strict=True))}
    sparse = {
        digest: SparseEmbedding(**platform.sparse.document(text).model_dump())
        for text, _, _, digest, _ in candidates
    }
    points = [
        VectorDocument(
            id=str(child_id),
            content=text,
            embedding=dense[digest],
            sparse_embedding=sparse[digest],
            meta={
                "user_id": lease.user_id,
                "source_id": str(source_id),
                "source_type": source_type,
                "doc_id": str(lease.doc_id),
                "version": lease.version,
                "is_active": False,
                "status": "processing",
                "parent_id": str(parent_id),
                "chunk_id": str(child_id),
                "content_hash": digest,
                "locator": locator,
            },
        )
        for text, child_id, parent_id, digest, locator in candidates
    ]
    return points, parents, children, len(candidates) - len(missing), embedding_ms


async def project_document(platform: Platform, lease: Lease) -> None:
    """提交新版的可检索状态后，再清理 Qdrant 中的旧版标记。"""
    async with locked_session(platform.engine, "document", lease.user_id, lease.doc_id) as session:
        async with session.begin():
            await fenced(session, lease, renew_seconds=platform.settings.lease_seconds)
            document = await get_document(session, lease.user_id, lease.doc_id)
            if document.deleted_at:
                raise LeaseLost
            version = await get_version(session, lease.user_id, lease.doc_id, lease.version)
            eval_decision = (version.provenance or {}).get("evaluation")
            rejected = version.status in {"failed", "deleted"} or (
                isinstance(eval_decision, dict) and eval_decision.get("passed") is False
            )
            if rejected:
                await finish(session, await fenced(session, lease))
                return
            needs_publish = version.status != "published"
            is_active = document.active_version is None or lease.version >= document.active_version
        if needs_publish:
            await platform.vectors.publish(lease.user_id, lease.doc_id, lease.version, is_active)
            await platform.graph_entities.project(
                lease.user_id, lease.doc_id, lease.version, active=is_active
            )
        async with session.begin():
            job = await fenced(session, lease)
            if needs_publish:
                if is_active:
                    document.active_version = lease.version
                version.status = "published"
                version.published_at = await session.scalar(select(func.clock_timestamp()))
            if document.active_version != lease.version or lease.version == 1:
                await finish(session, job)
                return

    # 活动版本已提交。即使旧版清理失败，新版仍可检索。
    # 此时可能有其他发布或删除操作，需要重新获取两把锁。
    async with locked_session(platform.engine, "document", lease.user_id, lease.doc_id) as session:
        async with session.begin():
            await fenced(session, lease, renew_seconds=platform.settings.lease_seconds)
            document = await get_document(session, lease.user_id, lease.doc_id)
            if document.deleted_at:
                raise LeaseLost
            is_current = document.active_version == lease.version
        if is_current:
            await platform.vectors.deactivate_older(lease.user_id, lease.doc_id, lease.version)
            await platform.graph_entities.project(
                lease.user_id, lease.doc_id, lease.version, active=False, older=True
            )
        async with session.begin():
            await finish(session, await fenced(session, lease))


async def delete_points(platform: Platform, lease: Lease) -> None:
    """清理不可见文档版本的向量及关系，保留原件和历史记录。"""
    async with locked_session(platform.engine, "document", lease.user_id, lease.doc_id) as session:
        async with session.begin():
            await fenced(session, lease, renew_seconds=platform.settings.lease_seconds)
            document = await get_document(session, lease.user_id, lease.doc_id)
            if lease.version is None:
                if not document.deleted_at:
                    raise LeaseLost
                should_delete = True
            else:
                version = await get_version(session, lease.user_id, lease.doc_id, lease.version)
                should_delete = (
                    version.status in {"failed", "deleted"}
                    and document.active_version != lease.version
                )
        if should_delete:
            await platform.vectors.delete(lease.user_id, lease.doc_id, version=lease.version)
            await platform.graph_entities.delete(lease.user_id, lease.doc_id, lease.version)
        async with session.begin():
            job = await fenced(session, lease)
            if should_delete:
                relations = delete(RagRelationship).where(
                    RagRelationship.user_id == lease.user_id,
                    RagRelationship.doc_id == lease.doc_id,
                )
                if lease.version is not None:
                    relations = relations.where(RagRelationship.version == lease.version)
                await session.execute(relations)
            await finish(session, job)
