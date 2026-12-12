"""用实体名称和别名定位图起点，沿用文档索引的版本生命周期。"""

from uuid import NAMESPACE_URL, UUID, uuid5

from qdrant_client import AsyncQdrantClient
from qdrant_client import models as q

from .core.embeddings import DENSE_DIMENSIONS, EmbeddingClient
from .core.m3_embeddings import M3EmbeddingClient
from .models import RagRelationship

GRAPH_COLLECTION = "vector_graph_entities"
WRITE_ORDER = {"wait": True, "ordering": q.WriteOrdering.STRONG}


def _exact(key: str, value: str | int | bool) -> q.FieldCondition:
    return q.FieldCondition(key=key, match=q.MatchValue(value=value))


class GraphEntityIndex:
    """索引实体名称与类型，关系和证据仍由 PostgreSQL 重新核验。"""

    def __init__(self, client: AsyncQdrantClient):
        self.client = client

    async def ensure(self) -> None:
        """由持有集合初始化锁的 API 或 Worker 创建实体索引。"""
        if not await self.client.collection_exists(GRAPH_COLLECTION):
            await self.client.create_collection(
                GRAPH_COLLECTION,
                vectors_config=q.VectorParams(size=DENSE_DIMENSIONS, distance=q.Distance.COSINE),
            )
        info = await self.client.get_collection(GRAPH_COLLECTION)
        for name, schema in (
            ("user_id", q.PayloadSchemaType.KEYWORD),
            ("doc_id", q.PayloadSchemaType.KEYWORD),
            ("source_id", q.PayloadSchemaType.KEYWORD),
            ("source_type", q.PayloadSchemaType.KEYWORD),
            ("entity_type", q.PayloadSchemaType.KEYWORD),
            ("roles", q.PayloadSchemaType.KEYWORD),
            ("profile", q.PayloadSchemaType.KEYWORD),
            ("version", q.PayloadSchemaType.INTEGER),
            ("active", q.PayloadSchemaType.BOOL),
        ):
            if name not in (info.payload_schema or {}):
                await self.client.create_payload_index(GRAPH_COLLECTION, name, schema, wait=True)

    async def prepare(
        self,
        embedding: EmbeddingClient | M3EmbeddingClient,
        relationships: list[RagRelationship],
        source_id: UUID,
        source_type: str,
    ) -> list[q.PointStruct]:
        """用同一版本内的独立实体构建向量，不重复编码文档切片。"""
        if not relationships:
            return []
        first = relationships[0]
        names: dict[tuple[str, str], set[str]] = {}
        roles: dict[tuple[str, str], set[str]] = {}
        for edge in relationships:
            for key, kind, aliases, role in (
                (edge.entity_key, edge.entity_type, edge.entity_aliases, "outgoing"),
                (edge.related_key, edge.related_type, edge.related_aliases, "incoming"),
            ):
                identity = (key, kind or "entity")
                names.setdefault(identity, set()).update(aliases or [])
                roles.setdefault(identity, set()).add(role)
        labels = [
            (key, kind, label)
            for (key, kind), aliases in names.items()
            for label in [key, *sorted(aliases - {key})[:8]]
        ]
        # 每个别名单独编码，避免短名称被编号或其他语言的别名冲淡。
        texts = list(dict.fromkeys(label for _, _, label in labels))
        by_label = dict(zip(texts, await embedding.embed(texts), strict=True))
        return [
            q.PointStruct(
                id=str(
                    uuid5(
                        NAMESPACE_URL,
                        f"{first.user_id}:{first.doc_id}:{first.version}:{kind}:{key}:{label}",
                    )
                ),
                vector=by_label[label],
                payload={
                    "user_id": first.user_id,
                    "doc_id": str(first.doc_id),
                    "version": first.version,
                    "source_id": str(source_id),
                    "source_type": source_type,
                    "entity_key": key,
                    "entity_type": kind,
                    "entity_label": label,
                    "roles": sorted(roles[(key, kind)]),
                    "profile": embedding.profile,
                    "active": False,
                },
            )
            for key, kind, label in labels
        ]

    async def upsert(self, points: list[q.PointStruct]) -> None:
        """写入待发布实体，重试时覆盖相同版本和实体的点。"""
        for start in range(0, len(points), 64):
            await self.client.upsert(GRAPH_COLLECTION, points[start : start + 64], **WRITE_ORDER)

    async def search(
        self,
        vector: list[float],
        user_id: str,
        profile: str,
        *,
        scoped: dict[str, list[str]],
        limit: int,
    ) -> list[tuple[str, str, str, float]]:
        """查找可见范围的实体近邻，返回实体键、命中别名、类型和余弦分数。"""
        conditions = [
            _exact("user_id", user_id),
            _exact("active", True),
            _exact("profile", profile),
        ]
        conditions.extend(
            q.FieldCondition(key=key, match=q.MatchAny(any=values))
            for key, values in scoped.items()
            if values
        )
        found = await self.client.query_points(
            GRAPH_COLLECTION,
            query=vector,
            query_filter=q.Filter(must=conditions),
            limit=limit,
            with_payload=["entity_key", "entity_type", "entity_label"],
        )
        return [
            (
                point.payload["entity_key"],
                point.payload["entity_type"],
                point.payload.get("entity_label", point.payload["entity_key"]),
                point.score,
            )
            for point in found.points
            if point.payload
        ]

    async def project(
        self, user_id: str, doc_id: UUID, version: int, *, active: bool, older: bool = False
    ) -> None:
        """发布指定版本，或停用它之前的实体记录。"""
        scope = [_exact("user_id", user_id), _exact("doc_id", str(doc_id))]
        if older:
            scope.append(q.FieldCondition(key="version", range=q.Range(lt=version)))
        else:
            scope.append(_exact("version", version))
        await self.client.set_payload(
            GRAPH_COLLECTION, {"active": active}, q.Filter(must=scope), **WRITE_ORDER
        )

    async def delete(self, user_id: str, doc_id: UUID, version: int | None) -> None:
        """清除一个文档或指定版本的实体索引内容。"""
        scope = [_exact("user_id", user_id), _exact("doc_id", str(doc_id))]
        if version is not None:
            scope.append(_exact("version", version))
        await self.client.delete(
            GRAPH_COLLECTION, q.FilterSelector(filter=q.Filter(must=scope)), **WRITE_ORDER
        )
