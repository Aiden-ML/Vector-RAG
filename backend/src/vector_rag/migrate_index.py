"""在停止旧版写入后，迁移索引格式并复用已有向量。"""

import asyncio
import sys
from dataclasses import replace

from haystack import Document
from haystack.dataclasses import SparseEmbedding
from haystack_integrations.document_stores.qdrant.converters import (
    convert_qdrant_point_to_haystack_document,
)
from qdrant_client.models import SparseVector

from .core.config import get_settings
from .core.db import lock
from .core.embeddings import COLLECTION, DENSE_VECTOR, SPARSE_VECTOR
from .core.m3_embeddings import PREVIOUS_M3_COLLECTION, M3EmbeddingClient
from .platform import Platform
from .vectors import LEGACY_COLLECTION


async def migrate_vectors(platform: Platform) -> int:
    """迁移可重试。原集合保留为回滚数据，验证计数后才标记新索引可用。"""
    if isinstance(platform.embedding, M3EmbeddingClient):
        return await _migrate_m3(platform, platform.embedding)
    index = platform.vectors
    client = index.client
    async with platform.sessions.begin() as session:
        await lock(session, "qdrant-schema")
        if not await client.collection_exists(LEGACY_COLLECTION):
            await index.ensure()
            return 0
        await index.ensure(migrating=True)
        info = await client.get_collection(COLLECTION)
        if (info.config.metadata or {}).get("vector_migration_complete"):
            return 0
        expected = (await client.count(LEGACY_COLLECTION, exact=True)).count
        copied = 0
        offset = None
        while True:
            records, offset = await client.scroll(
                LEGACY_COLLECTION,
                offset=offset,
                limit=64,
                with_payload=True,
                with_vectors=True,
            )
            documents = []
            for record in records:
                payload = dict(record.payload or {})
                vectors = record.vector
                sparse = vectors.get(SPARSE_VECTOR) if isinstance(vectors, dict) else None
                dense = vectors.get(DENSE_VECTOR) if isinstance(vectors, dict) else None
                if not isinstance(sparse, SparseVector) or not isinstance(dense, list):
                    raise RuntimeError(
                        "Vector index migration found a point with incompatible vectors"
                    )
                documents.append(
                    Document(
                        id=str(payload["chunk_id"]),
                        content=payload.pop("content"),
                        meta=payload,
                        embedding=dense,
                        sparse_embedding=SparseEmbedding(**sparse.model_dump()),
                    )
                )
            if documents:
                await index.upsert(documents)
                copied += len(documents)
            if offset is None:
                break
        if (
            copied != expected
            or (await client.count(LEGACY_COLLECTION, exact=True)).count != expected
            or (await client.count(COLLECTION, exact=True)).count != expected
        ):
            raise RuntimeError(
                "Vector index migration did not verify. Keep the old index and retry"
            )
        await client.update_collection(COLLECTION, metadata={"vector_migration_complete": True})
        return copied


async def _migrate_m3(platform: Platform, encoder: M3EmbeddingClient) -> int:
    """从当前文档集合重建两类向量，保留文档身份、版本及可见状态。"""
    index = platform.vectors
    client = index.client
    async with platform.sessions.begin() as session:
        await lock(session, "qdrant-schema")
        await index.ensure(migrating=True)
        info = await client.get_collection(index.collection)
        if (info.config.metadata or {}).get("vector_m3_migration_complete"):
            return 0
        # 旧本地索引可能有独立发布的新版本，优先从该集合迁移。
        source = COLLECTION
        if (
            await client.collection_exists(PREVIOUS_M3_COLLECTION)
            and (await client.count(PREVIOUS_M3_COLLECTION, exact=True)).count
        ):
            source = PREVIOUS_M3_COLLECTION
        if not await client.collection_exists(source):
            if (
                await client.collection_exists(LEGACY_COLLECTION)
                and (await client.count(LEGACY_COLLECTION, exact=True)).count
            ):
                raise RuntimeError("Migrate the legacy collection to vector_chunks first")
            return 0
        expected = (await client.count(source, exact=True)).count
        copied = 0
        offset = None
        while True:
            records, offset = await client.scroll(
                source, offset=offset, limit=32, with_payload=True, with_vectors=False
            )
            docs = [
                convert_qdrant_point_to_haystack_document(record, use_sparse_embeddings=True)
                for record in records
            ]
            if any(not doc.content or doc.id != str(doc.meta.get("chunk_id")) for doc in docs):
                raise RuntimeError("BGE-M3 migration found a chunk without source text or ID")
            vectors = await encoder.embed([doc.content for doc in docs])
            await index.upsert(
                [
                    replace(
                        doc,
                        embedding=dense,
                        sparse_embedding=SparseEmbedding(
                            **platform.sparse.document(doc.content).model_dump()
                        ),
                    )
                    for doc, dense in zip(docs, vectors, strict=True)
                ]
            )
            copied += len(docs)
            if offset is None:
                break
        if (
            copied != expected
            or (await client.count(source, exact=True)).count != expected
            or (await client.count(index.collection, exact=True)).count != expected
        ):
            raise RuntimeError("BGE-M3 migration counts differ; leave the old collection in place")
        await client.update_collection(
            index.collection, metadata={"vector_m3_migration_complete": True}
        )
        return copied


async def _run() -> None:
    platform = Platform(get_settings())
    try:
        print(f"Vector index migrated: {await migrate_vectors(platform)} chunks")
    finally:
        await platform.close()


def main() -> None:
    """从应用环境读取配置并执行迁移。执行期间应停止旧版写入。"""
    asyncio.run(_run(), loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None)


if __name__ == "__main__":
    main()
