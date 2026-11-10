"""Haystack 2.x async components for the Vector RAG retrieval pipeline."""

from time import perf_counter
from typing import Any
from uuid import UUID

from haystack import Document as HaystackDocument
from haystack import component
from qdrant_client import models as q
from sqlalchemy import select, tuple_

from ..core.embeddings import COLLECTION, DENSE_VECTOR, SPARSE_VECTOR
from ..core.errors import VectorError
from ..core.visibility import visible_chunk_ids
from ..models import ParentChunk
from ..platform import Platform
from ..vectors import field
from .clients import VectorLLMClient, VectorRerankClient
from .contracts import VectorRetrievalMode, VectorSearchFilters


@component
class VectorQueryRewriter:
    """Optionally optimize user queries via VectorLLMClient before retrieval."""

    def __init__(self, llm: VectorLLMClient):
        self._llm = llm

    @component.output_types(
        effective_query=str,
        rewrite_ms=int,
        warnings=list[str],
    )
    def run(
        self, query: str, rewrite_query: bool = False
    ) -> dict[str, Any]:  # pragma: no cover - async pipeline uses run_async
        raise NotImplementedError("Run VectorQueryRewriter inside Haystack AsyncPipeline")

    @component.output_types(
        effective_query=str,
        rewrite_ms=int,
        warnings=list[str],
    )
    async def run_async(self, query: str, rewrite_query: bool = False) -> dict[str, Any]:
        warnings: list[str] = []
        if not rewrite_query:
            return {"effective_query": query, "rewrite_ms": 0, "warnings": warnings}
        if not self._llm.enabled:
            warnings.append("query_rewrite_unconfigured")
            return {"effective_query": query, "rewrite_ms": 0, "warnings": warnings}
        started = perf_counter()
        try:
            effective = await self._llm.rewrite_query(query)
        except VectorError:
            warnings.append("query_rewrite_fallback")
            effective = query
        elapsed = round(1000 * (perf_counter() - started))
        return {"effective_query": effective, "rewrite_ms": elapsed, "warnings": warnings}


@component
class VectorQdrantHybridRetriever:
    """Retrieve owner-scoped published chunks from Qdrant using Vector's shared encoders."""

    def __init__(self, platform: Platform):
        self._platform = platform

    @component.output_types(
        documents=list[HaystackDocument],
        candidate_count=int,
        embed_ms=int,
        search_ms=int,
    )
    def run(
        self,
        query: str,
        user_id: str,
        mode: VectorRetrievalMode = "hybrid",
        candidate_k: int = 20,
        filters: VectorSearchFilters | None = None,
    ) -> dict[str, Any]:  # pragma: no cover - async pipeline uses run_async
        raise NotImplementedError("Run VectorQdrantHybridRetriever inside Haystack AsyncPipeline")

    @staticmethod
    def _build_filter(user_id: str, filters: VectorSearchFilters | None) -> q.Filter:
        must: list[q.Condition] = [
            field("user_id", user_id),
            field("status", "published"),
            field("is_active", True),
        ]
        if filters is not None:
            if filters.source_ids:
                must.append(
                    q.FieldCondition(
                        key="source_id",
                        match=q.MatchAny(any=[str(item) for item in filters.source_ids]),
                    )
                )
            if filters.source_types:
                must.append(
                    q.FieldCondition(
                        key="source_type",
                        match=q.MatchAny(any=list(filters.source_types)),
                    )
                )
            if filters.doc_ids:
                must.append(
                    q.FieldCondition(
                        key="doc_id",
                        match=q.MatchAny(any=[str(item) for item in filters.doc_ids]),
                    )
                )
        return q.Filter(must=must)

    @component.output_types(
        documents=list[HaystackDocument],
        candidate_count=int,
        embed_ms=int,
        search_ms=int,
    )
    async def run_async(
        self,
        query: str,
        user_id: str,
        mode: VectorRetrievalMode = "hybrid",
        candidate_k: int = 20,
        filters: VectorSearchFilters | None = None,
    ) -> dict[str, Any]:
        qdrant_filter = self._build_filter(user_id, filters)
        dense_vec: list[float] | None = None
        sparse_vec: q.SparseVector | None = None

        embed_started = perf_counter()
        if mode in ("hybrid", "dense"):
            try:
                dense_vec = (await self._platform.embedding.embed([query]))[0]
            except VectorError:
                raise
            except Exception:
                raise VectorError(
                    "embedding_unavailable",
                    "Vector embedding service is unavailable",
                    503,
                ) from None
        if mode in ("hybrid", "sparse"):
            sparse_vec = self._platform.sparse.query(query)
        embed_ms = round(1000 * (perf_counter() - embed_started))

        search_started = perf_counter()
        try:
            client = self._platform.vectors.client
            if mode == "hybrid" and dense_vec is not None and sparse_vec is not None:
                prefetches = [
                    q.Prefetch(
                        query=dense_vec,
                        using=DENSE_VECTOR,
                        filter=qdrant_filter,
                        limit=candidate_k,
                    )
                ]
                if sparse_vec.indices:
                    prefetches.append(
                        q.Prefetch(
                            query=sparse_vec,
                            using=SPARSE_VECTOR,
                            filter=qdrant_filter,
                            limit=candidate_k,
                        )
                    )
                response = await client.query_points(
                    collection_name=COLLECTION,
                    prefetch=prefetches,
                    query=q.FusionQuery(fusion=q.Fusion.RRF),
                    query_filter=qdrant_filter,
                    limit=candidate_k,
                    with_payload=True,
                )
            elif mode == "dense" and dense_vec is not None:
                response = await client.query_points(
                    collection_name=COLLECTION,
                    query=dense_vec,
                    using=DENSE_VECTOR,
                    query_filter=qdrant_filter,
                    limit=candidate_k,
                    with_payload=True,
                )
            elif mode == "sparse" and sparse_vec is not None and sparse_vec.indices:
                response = await client.query_points(
                    collection_name=COLLECTION,
                    query=sparse_vec,
                    using=SPARSE_VECTOR,
                    query_filter=qdrant_filter,
                    limit=candidate_k,
                    with_payload=True,
                )
            else:
                return {
                    "documents": [],
                    "candidate_count": 0,
                    "embed_ms": embed_ms,
                    "search_ms": 0,
                }
        except Exception:
            raise VectorError(
                "retrieval_unavailable", "Vector Qdrant retrieval failed", 503
            ) from None
        search_ms = round(1000 * (perf_counter() - search_started))

        docs: list[HaystackDocument] = []
        for point in response.points:
            payload = point.payload or {}
            content = payload.get("content")
            if not isinstance(content, str) or not payload.get("chunk_id"):
                continue
            docs.append(
                HaystackDocument(
                    id=str(payload["chunk_id"]),
                    content=content,
                    score=float(point.score),
                    meta={
                        "user_id": payload.get("user_id"),
                        "source_id": payload.get("source_id"),
                        "source_type": payload.get("source_type"),
                        "doc_id": payload.get("doc_id"),
                        "version": payload.get("version"),
                        "parent_id": payload.get("parent_id"),
                        "chunk_id": payload.get("chunk_id"),
                        "locator": payload.get("locator") or {},
                    },
                )
            )
        return {
            "documents": docs,
            "candidate_count": len(docs),
            "embed_ms": embed_ms,
            "search_ms": search_ms,
        }


@component
class VectorVisibilityHydrator:
    """Double-check PostgreSQL visibility (active published version) and hydrate ParentChunks."""

    def __init__(self, platform: Platform):
        self._platform = platform

    @component.output_types(
        documents=list[HaystackDocument],
        visible_count=int,
        parent_hydrated=bool,
        visibility_ms=int,
    )
    def run(
        self,
        documents: list[HaystackDocument],
        user_id: str,
        include_parent: bool = True,
    ) -> dict[str, Any]:  # pragma: no cover - async pipeline uses run_async
        raise NotImplementedError("Run VectorVisibilityHydrator inside Haystack AsyncPipeline")

    @component.output_types(
        documents=list[HaystackDocument],
        visible_count=int,
        parent_hydrated=bool,
        visibility_ms=int,
    )
    async def run_async(
        self,
        documents: list[HaystackDocument],
        user_id: str,
        include_parent: bool = True,
    ) -> dict[str, Any]:
        if not documents:
            return {
                "documents": [],
                "visible_count": 0,
                "parent_hydrated": False,
                "visibility_ms": 0,
            }

        started = perf_counter()
        candidates: list[tuple[UUID, int, UUID]] = []
        parsed_docs: list[tuple[HaystackDocument, UUID, int, UUID, UUID]] = []
        for doc in documents:
            try:
                doc_id = UUID(str(doc.meta["doc_id"]))
                version = int(doc.meta["version"])
                chunk_id = UUID(str(doc.meta["chunk_id"]))
                parent_id = UUID(str(doc.meta["parent_id"]))
            except (KeyError, ValueError, TypeError):
                continue
            candidates.append((doc_id, version, chunk_id))
            parsed_docs.append((doc, doc_id, version, chunk_id, parent_id))

        async with self._platform.sessions() as session:
            allowed = await visible_chunk_ids(session, user_id, candidates)
            visible_docs = [
                (doc, doc_id, version, parent_id)
                for doc, doc_id, version, chunk_id, parent_id in parsed_docs
                if chunk_id in allowed
            ]
            parents_by_key: dict[tuple[UUID, int, UUID], ParentChunk] = {}
            hydrated = False
            if include_parent and visible_docs:
                parent_keys = list(
                    dict.fromkeys(
                        (doc_id, version, parent_id)
                        for _, doc_id, version, parent_id in visible_docs
                    )
                )
                rows = await session.scalars(
                    select(ParentChunk).where(
                        ParentChunk.user_id == user_id,
                        tuple_(ParentChunk.doc_id, ParentChunk.version, ParentChunk.id).in_(
                            parent_keys
                        ),
                    )
                )
                parents_by_key = {(row.doc_id, row.version, row.id): row for row in rows}
                hydrated = bool(parents_by_key)

        result: list[HaystackDocument] = []
        for doc, doc_id, version, parent_id in visible_docs:
            meta = dict(doc.meta)
            parent = parents_by_key.get((doc_id, version, parent_id))
            if parent is not None:
                meta["parent_content"] = parent.content
                meta["parent_locator"] = parent.locator
            result.append(
                HaystackDocument(
                    id=doc.id,
                    content=doc.content,
                    score=doc.score,
                    meta=meta,
                )
            )

        elapsed = round(1000 * (perf_counter() - started))
        return {
            "documents": result,
            "visible_count": len(result),
            "parent_hydrated": hydrated,
            "visibility_ms": elapsed,
        }


@component
class VectorReranker:
    """Optionally rerank visible Haystack Documents and enforce top_k / min_score cutoffs."""

    def __init__(self, reranker: VectorRerankClient):
        self._reranker = reranker

    @component.output_types(
        documents=list[HaystackDocument],
        rerank_applied=bool,
        rerank_ms=int,
        warnings=list[str],
    )
    def run(
        self,
        query: str,
        documents: list[HaystackDocument],
        top_k: int = 5,
        use_rerank: bool = False,
        min_score: float | None = None,
    ) -> dict[str, Any]:  # pragma: no cover - async pipeline uses run_async
        raise NotImplementedError("Run VectorReranker inside Haystack AsyncPipeline")

    @component.output_types(
        documents=list[HaystackDocument],
        rerank_applied=bool,
        rerank_ms=int,
        warnings=list[str],
    )
    async def run_async(
        self,
        query: str,
        documents: list[HaystackDocument],
        top_k: int = 5,
        use_rerank: bool = False,
        min_score: float | None = None,
    ) -> dict[str, Any]:
        warnings: list[str] = []
        if not documents:
            return {
                "documents": [],
                "rerank_applied": False,
                "rerank_ms": 0,
                "warnings": warnings,
            }

        ordered = documents
        rerank_applied = False
        rerank_ms = 0

        if use_rerank:
            if not self._reranker.enabled:
                warnings.append("rerank_unconfigured")
            else:
                started = perf_counter()
                try:
                    texts = [doc.content or "" for doc in documents]
                    ranked = await self._reranker.rerank(query, texts, top_n=top_k)
                    reranked_docs: list[HaystackDocument] = []
                    for idx, rscore in ranked:
                        src = documents[idx]
                        meta = dict(src.meta)
                        meta["rerank_score"] = rscore
                        reranked_docs.append(
                            HaystackDocument(
                                id=src.id,
                                content=src.content,
                                score=src.score,
                                meta=meta,
                            )
                        )
                    ordered = reranked_docs
                    rerank_applied = True
                except VectorError:
                    warnings.append("rerank_fallback")
                rerank_ms = round(1000 * (perf_counter() - started))

        if min_score is not None:
            ordered = [
                doc
                for doc in ordered
                if (
                    doc.meta.get("rerank_score")
                    if rerank_applied
                    else (doc.score if doc.score is not None else 0.0)
                )
                >= min_score
            ]

        return {
            "documents": ordered[:top_k],
            "rerank_applied": rerank_applied,
            "rerank_ms": rerank_ms,
            "warnings": warnings,
        }
