"""管理共用的 Qdrant 集合，并控制文档向量写入顺序。"""

from uuid import UUID

from haystack import Document
from haystack.components.writers import DocumentWriter
from haystack.document_stores.types import DuplicatePolicy
from haystack.utils import Secret
from haystack_integrations.document_stores.qdrant import QdrantDocumentStore
from haystack_integrations.document_stores.qdrant.converters import (
    DENSE_VECTORS_NAME,
    SPARSE_VECTORS_NAME,
    convert_qdrant_point_to_haystack_document,
)
from qdrant_client import AsyncQdrantClient
from qdrant_client import models as q

from .core.embeddings import COLLECTION, DENSE_DIMENSIONS
from .core.m3_embeddings import PREVIOUS_M3_COLLECTION

LEGACY_COLLECTION = "enterprise_chunks"

PAYLOAD_INDEXES = {
    "user_id": q.PayloadSchemaType.KEYWORD,
    "doc_id": q.PayloadSchemaType.KEYWORD,
    "version": q.PayloadSchemaType.INTEGER,
    "status": q.PayloadSchemaType.KEYWORD,
    "is_active": q.PayloadSchemaType.BOOL,
}
ORDER = {"wait": True, "ordering": q.WriteOrdering.STRONG}


def field(name: str, value: str | int | bool) -> q.FieldCondition:
    return q.FieldCondition(key=f"meta.{name}", match=q.MatchValue(value=value))


def document_filter(user_id: str, doc_id: UUID) -> q.Filter:
    return q.Filter(must=[field("user_id", user_id), field("doc_id", str(doc_id))])


class VectorIndex:
    """只访问 Vector 自有集合，按所有者和文档限制操作范围。"""

    def __init__(
        self,
        client: AsyncQdrantClient,
        url: str,
        api_key: str | None = None,
        *,
        collection: str | None = None,
    ):
        self.client = client
        self.collection = collection or COLLECTION
        self.store = QdrantDocumentStore(
            url=url,
            api_key=Secret.from_token(api_key) if api_key else None,
            index=self.collection,
            embedding_dim=DENSE_DIMENSIONS,
            use_sparse_embeddings=True,
            sparse_idf=True,
            progress_bar=False,
            timeout=10,
        )
        self._writer = DocumentWriter(document_store=self.store, policy=DuplicatePolicy.OVERWRITE)

    async def ensure(self, *, migrating: bool = False) -> None:
        """创建集合和索引，已有结构不兼容时拒绝使用。"""
        if (
            not migrating
            and self.collection == COLLECTION
            and await self.client.collection_exists(LEGACY_COLLECTION)
        ):
            if (await self.client.count(LEGACY_COLLECTION, exact=True)).count:
                if not await self.client.collection_exists(self.collection):
                    raise RuntimeError("Run vector-migrate-index before starting Vector")
                current = await self.client.get_collection(self.collection)
                if not (current.config.metadata or {}).get("vector_migration_complete"):
                    raise RuntimeError("Run vector-migrate-index before starting Vector")
        try:
            await self.store.count_documents_async()
        except Exception:
            raise RuntimeError("Vector index is unavailable or incompatible") from None
        info = await self.client.get_collection(self.collection)
        if (
            not migrating
            and self.collection != COLLECTION
            and not (info.config.metadata or {}).get("vector_m3_migration_complete")
        ):
            for previous in (PREVIOUS_M3_COLLECTION, COLLECTION, LEGACY_COLLECTION):
                if (
                    await self.client.collection_exists(previous)
                    and (await self.client.count(previous, exact=True)).count
                ):
                    raise RuntimeError(
                        "Run vector-migrate-index with BGE-M3 before starting Vector"
                    )
        for name, schema in PAYLOAD_INDEXES.items():
            name = f"meta.{name}"
            existing = (info.payload_schema or {}).get(name)
            if existing is None:
                await self.client.create_payload_index(self.collection, name, schema, wait=True)
            elif existing.data_type.value != schema.value:
                raise RuntimeError("Incompatible Vector payload index")

    async def previous_vectors(
        self, user_id: str, doc_id: UUID, version: int
    ) -> dict[str, list[float]]:
        """按清洗后文本的摘要返回当前账户指定版本的已存向量。"""
        result = {}
        filters = document_filter(user_id, doc_id)
        filters.must.append(field("version", version))
        offset = None
        while True:
            records, offset = await self.client.scroll(
                self.collection,
                scroll_filter=filters,
                limit=128,
                offset=offset,
                with_vectors=[DENSE_VECTORS_NAME],
                with_payload=["meta.content_hash"],
            )
            for record in records:
                if (
                    record.payload
                    and isinstance(record.vector, dict)
                    and DENSE_VECTORS_NAME in record.vector
                ):
                    result[record.payload["meta"]["content_hash"]] = record.vector[
                        DENSE_VECTORS_NAME
                    ]
            if offset is None:
                return result

    async def upsert(self, documents: list[Document]) -> None:
        await self._writer.run_async(documents=documents)

    async def hybrid(
        self,
        dense: list[float],
        sparse: q.SparseVector,
        filters: q.Filter,
        candidate_k: int,
        *,
        return_embedding: bool,
        prefetch_k: int | None = None,
    ) -> list[Document]:
        """预取两路可见切片，按倒数排名融合后截取候选。"""
        depth = prefetch_k if prefetch_k is not None else candidate_k
        sparse_prefetch = q.Prefetch(
            query=sparse, using=SPARSE_VECTORS_NAME, filter=filters, limit=depth
        )
        dense_prefetch = q.Prefetch(
            query=dense, using=DENSE_VECTORS_NAME, filter=filters, limit=depth
        )
        response = await self.client.query_points(
            self.collection,
            prefetch=[sparse_prefetch, dense_prefetch],
            query=q.FusionQuery(fusion=q.Fusion.RRF),
            limit=candidate_k,
            with_payload=True,
            with_vectors=return_embedding,
        )
        points = response.points
        return [
            convert_qdrant_point_to_haystack_document(point, use_sparse_embeddings=True)
            for point in points
        ]

    async def chunks(self, ids: list[UUID]) -> list[Document]:
        """按逻辑切片 ID 读取同一集合中的原文。调用方随后再次核验权限。"""
        return await self.store.get_documents_by_id_async([str(chunk_id) for chunk_id in ids])

    async def close(self) -> None:
        await self.store.close_async()

    async def publish(self, user_id: str, doc_id: UUID, version: int, active: bool) -> None:
        filters = document_filter(user_id, doc_id)
        filters.must.append(field("version", version))
        await self.client.set_payload(
            self.collection,
            {"status": "published", "is_active": active},
            filters,
            key="meta",
            **ORDER,
        )

    async def deactivate_older(self, user_id: str, doc_id: UUID, version: int) -> None:
        filters = document_filter(user_id, doc_id)
        filters.must.append(q.FieldCondition(key="meta.version", range=q.Range(lt=version)))
        await self.client.set_payload(
            self.collection, {"is_active": False}, filters, key="meta", **ORDER
        )

    async def delete(self, user_id: str, doc_id: UUID, *, version: int | None = None) -> None:
        filters = document_filter(user_id, doc_id)
        if version is not None:
            filters.must.append(field("version", version))
        await self.client.delete(
            self.collection,
            q.FilterSelector(filter=filters),
            **ORDER,
        )
