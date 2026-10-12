"""Manage the shared Qdrant schema and strongly ordered document projections."""

from uuid import UUID

from qdrant_client import AsyncQdrantClient
from qdrant_client import models as q

from .core.embeddings import COLLECTION, DENSE_DIMENSIONS, DENSE_VECTOR, SPARSE_VECTOR

PAYLOAD_INDEXES = {
    "user_id": q.PayloadSchemaType.KEYWORD,
    "doc_id": q.PayloadSchemaType.KEYWORD,
    "version": q.PayloadSchemaType.INTEGER,
    "status": q.PayloadSchemaType.KEYWORD,
    "is_active": q.PayloadSchemaType.BOOL,
}
ORDER = {"wait": True, "ordering": q.WriteOrdering.STRONG}


def field(name: str, value: str | int | bool) -> q.FieldCondition:
    return q.FieldCondition(key=name, match=q.MatchValue(value=value))


def document_filter(user_id: str, doc_id: UUID) -> q.Filter:
    return q.Filter(must=[field("user_id", user_id), field("doc_id", str(doc_id))])


class VectorIndex:
    """Access only the Vector collection with owner- and document-scoped selectors."""

    def __init__(self, client: AsyncQdrantClient):
        self.client = client

    async def ensure(self) -> None:
        """Create the collection and indexes, or reject an incompatible vector schema."""
        if not await self.client.collection_exists(COLLECTION):
            await self.client.create_collection(
                COLLECTION,
                vectors_config={
                    DENSE_VECTOR: q.VectorParams(size=DENSE_DIMENSIONS, distance=q.Distance.COSINE)
                },
                sparse_vectors_config={
                    SPARSE_VECTOR: q.SparseVectorParams(modifier=q.Modifier.IDF)
                },
            )
        info = await self.client.get_collection(COLLECTION)
        vectors = info.config.params.vectors
        dense = vectors.get(DENSE_VECTOR) if isinstance(vectors, dict) else None
        sparse = (info.config.params.sparse_vectors or {}).get(SPARSE_VECTOR)
        if (
            not dense
            or dense.size != DENSE_DIMENSIONS
            or dense.distance != q.Distance.COSINE
            or not sparse
            or sparse.modifier != q.Modifier.IDF
        ):
            raise RuntimeError("Incompatible Vector collection schema")
        for name, schema in PAYLOAD_INDEXES.items():
            existing = (info.payload_schema or {}).get(name)
            if existing is None:
                await self.client.create_payload_index(COLLECTION, name, schema, wait=True)
            elif existing.data_type.value != schema.value:
                raise RuntimeError("Incompatible Vector payload index")

    async def previous_vectors(
        self, user_id: str, doc_id: UUID, version: int
    ) -> dict[str, list[float]]:
        """Return stored vectors keyed by clean-content hash for an owned version."""
        result = {}
        filters = document_filter(user_id, doc_id)
        filters.must.append(field("version", version))
        offset = None
        while True:
            records, offset = await self.client.scroll(
                COLLECTION,
                scroll_filter=filters,
                limit=128,
                offset=offset,
                with_vectors=[DENSE_VECTOR],
                with_payload=["content_hash"],
            )
            for record in records:
                if (
                    record.payload
                    and isinstance(record.vector, dict)
                    and DENSE_VECTOR in record.vector
                ):
                    result[record.payload["content_hash"]] = record.vector[DENSE_VECTOR]
            if offset is None:
                return result

    async def upsert(self, points: list[q.PointStruct]) -> None:
        await self.client.upsert(COLLECTION, points, **ORDER)

    async def publish(self, user_id: str, doc_id: UUID, version: int, active: bool) -> None:
        filters = document_filter(user_id, doc_id)
        filters.must.append(field("version", version))
        await self.client.set_payload(
            COLLECTION,
            {"status": "published", "is_active": active},
            filters,
            **ORDER,
        )

    async def deactivate_older(self, user_id: str, doc_id: UUID, version: int) -> None:
        filters = document_filter(user_id, doc_id)
        filters.must.append(q.FieldCondition(key="version", range=q.Range(lt=version)))
        await self.client.set_payload(COLLECTION, {"is_active": False}, filters, **ORDER)

    async def delete(self, user_id: str, doc_id: UUID, *, version: int | None = None) -> None:
        filters = document_filter(user_id, doc_id)
        if version is not None:
            filters.must.append(field("version", version))
        await self.client.delete(
            COLLECTION,
            q.FilterSelector(filter=filters),
            **ORDER,
        )
