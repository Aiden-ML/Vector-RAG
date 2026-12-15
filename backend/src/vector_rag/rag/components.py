"""Vector 检索流水线的异步组件。"""

from dataclasses import replace
from math import hypot
from time import perf_counter
from typing import Any
from uuid import UUID

from haystack import Document as VectorPipelineDocument
from haystack import component
from haystack.components.rankers import MetaFieldRanker
from haystack.dataclasses import SparseEmbedding
from haystack_integrations.components.retrievers.qdrant import (
    QdrantEmbeddingRetriever,
    QdrantSparseEmbeddingRetriever,
)
from qdrant_client import models as q
from sqlalchemy import select, tuple_

from ..core.errors import VectorError
from ..core.visibility import visible_chunk_ids
from ..models import ParentChunk
from ..platform import Platform
from ..vectors import field
from .clients import VectorLLMClient, VectorRerankClient
from .contracts import (
    DEFAULT_CANDIDATE_K,
    DEFAULT_TOP_K,
    DEFAULT_USE_RERANK,
    VectorRetrievalMode,
    VectorSearchFilters,
)
from .graph import GraphSearchStats, find_graph_chunks, graph_predicate
from .graph_schema import GraphTraversalOptions

GRAPH_SEED_MIN_SIMILARITY = 0.62
GRAPH_SEED_DOCUMENT_LIMIT = 5


@component
class VectorQueryRewriter:
    """检索前可用模型改写用户查询。"""

    def __init__(self, llm: VectorLLMClient):
        self._llm = llm

    @component.output_types(
        effective_query=str,
        rewrite_ms=int,
        warnings=list[str],
    )
    def run(
        self, query: str, rewrite_query: bool = False
    ) -> dict[str, Any]:  # pragma: no cover - 异步流水线使用 run_async。
        raise NotImplementedError("Run VectorQueryRewriter inside the Vector pipeline")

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
    """使用共享编码器从 Qdrant 检索当前账户已发布的文本块。"""

    def __init__(self, platform: Platform, edge_ranker: VectorRerankClient | None = None):
        self._platform = platform
        self._edge_ranker = edge_ranker
        store = platform.vectors.store
        self._dense = QdrantEmbeddingRetriever(document_store=store)
        self._sparse = QdrantSparseEmbeddingRetriever(document_store=store)

    @component.output_types(
        documents=list[VectorPipelineDocument],
        candidate_count=int,
        embed_ms=int,
        search_ms=int,
        graph_ms=int,
        graph_candidate_count=int,
        graph_seed_count=int,
        graph_edge_count=int,
        graph_new_candidate_count=int,
    )
    def run(
        self,
        query: str,
        user_id: str,
        mode: VectorRetrievalMode = "hybrid",
        candidate_k: int = DEFAULT_CANDIDATE_K,
        filters: VectorSearchFilters | None = None,
        graph_query: str | None = None,
        graph_options: GraphTraversalOptions | None = None,
        graph_candidate_k: int = 8,
        use_rerank: bool = DEFAULT_USE_RERANK,
        hybrid_prefetch_k: int | None = None,
    ) -> dict[str, Any]:  # pragma: no cover - 异步流水线使用 run_async。
        raise NotImplementedError("Run VectorQdrantHybridRetriever inside the Vector pipeline")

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
                        key="meta.source_id",
                        match=q.MatchAny(any=[str(item) for item in filters.source_ids]),
                    )
                )
            if filters.source_types:
                must.append(
                    q.FieldCondition(
                        key="meta.source_type",
                        match=q.MatchAny(any=list(filters.source_types)),
                    )
                )
            if filters.doc_ids:
                must.append(
                    q.FieldCondition(
                        key="meta.doc_id",
                        match=q.MatchAny(any=[str(item) for item in filters.doc_ids]),
                    )
                )
        return q.Filter(must=must)

    @component.output_types(
        documents=list[VectorPipelineDocument],
        candidate_count=int,
        embed_ms=int,
        search_ms=int,
        graph_ms=int,
        graph_candidate_count=int,
        graph_seed_count=int,
        graph_edge_count=int,
        graph_new_candidate_count=int,
    )
    async def run_async(
        self,
        query: str,
        user_id: str,
        mode: VectorRetrievalMode = "hybrid",
        candidate_k: int = DEFAULT_CANDIDATE_K,
        filters: VectorSearchFilters | None = None,
        graph_query: str | None = None,
        graph_options: GraphTraversalOptions | None = None,
        graph_candidate_k: int = 8,
        use_rerank: bool = DEFAULT_USE_RERANK,
        hybrid_prefetch_k: int | None = None,
    ) -> dict[str, Any]:
        filters_for_store = self._build_filter(user_id, filters)
        embed_started = perf_counter()
        embedding = self._platform.embedding
        dense_vec = sparse = None
        if mode not in {"sparse", "graph"}:
            dense_vec = await embedding.embed_query(query)
        if mode not in {"dense", "graph"}:
            sparse = self._platform.sparse.query(query)
        sparse_vec = SparseEmbedding(**sparse.model_dump()) if sparse and sparse.indices else None
        embed_ms = round(1000 * (perf_counter() - embed_started))

        search_started = perf_counter()
        options = {"filters": filters_for_store, "top_k": candidate_k}
        try:
            if dense_vec is not None and sparse_vec is not None:
                result = {
                    "documents": await self._platform.vectors.hybrid(
                        dense_vec,
                        sparse,
                        filters_for_store,
                        candidate_k,
                        return_embedding=mode == "hybrid_graph",
                        prefetch_k=hybrid_prefetch_k,
                    )
                }
            elif dense_vec is not None:
                result = await self._dense.run_async(
                    query_embedding=dense_vec,
                    return_embedding=mode == "hybrid_graph",
                    **options,
                )
            elif sparse_vec is not None:
                result = await self._sparse.run_async(query_sparse_embedding=sparse_vec, **options)
            else:
                result = {"documents": []}
        except Exception:
            raise VectorError("retrieval_unavailable", "Vector retrieval failed", 503) from None
        search_ms = round(1000 * (perf_counter() - search_started))

        documents = result["documents"]
        graph_ms = graph_candidate_count = graph_new = 0
        graph_stats = GraphSearchStats()
        if mode in {"graph", "hybrid_graph"}:
            started = perf_counter()
            semantic_candidates: dict[UUID, float] = {}
            if dense_vec:
                query_norm = hypot(*dense_vec)
                for document in documents[:GRAPH_SEED_DOCUMENT_LIMIT] if query_norm else ():
                    vector = document.embedding
                    if not vector or len(vector) != len(dense_vec):
                        continue
                    norm = hypot(*vector)
                    if norm:
                        cosine = sum(a * b for a, b in zip(dense_vec, vector, strict=True)) / (
                            query_norm * norm
                        )
                        if cosine >= GRAPH_SEED_MIN_SIMILARITY:
                            try:
                                semantic_candidates[UUID(document.id)] = cosine
                            except ValueError:
                                continue
            paths = await find_graph_chunks(
                self._platform,
                user_id,
                graph_query or query,
                filters,
                candidate_k if mode == "graph" else max(graph_candidate_k, 2),
                semantic_candidates=semantic_candidates,
                edge_ranker=self._edge_ranker if use_rerank else None,
                query_vector=dense_vec,
                options=graph_options,
                stats=graph_stats,
            )
            if paths:
                records = await self._platform.vectors.chunks(list(paths))
                allowed = {
                    record.id: record
                    for record in records
                    if record.meta.get("user_id") == user_id
                    and record.meta.get("status") == "published"
                    and record.meta.get("is_active") is True
                }
                graph_paths = {
                    str(chunk_id): [step.model_dump(mode="json") for step in path]
                    for chunk_id, path in paths.items()
                    if str(chunk_id) in allowed
                    and all(str(step.chunk_id) in allowed for step in path)
                }
                graph_candidate_count = len(graph_paths)
                text_ids = {doc.id for doc in documents}
                new_ids = [doc_id for doc_id in graph_paths if doc_id not in text_ids]
                budget = candidate_k if mode == "graph" else graph_candidate_k
                graph_new = min(len(new_ids), budget)
                documents = [
                    replace(
                        doc,
                        meta={
                            **doc.meta,
                            "graph_path": graph_paths[doc.id],
                            "graph_rank_with_context": False,
                        },
                    )
                    if doc.id in graph_paths
                    else doc
                    for doc in documents
                ]
                documents.extend(
                    replace(
                        allowed[doc_id],
                        score=1 / (index + 1),
                        meta={
                            **allowed[doc_id].meta,
                            "graph_path": graph_paths[doc_id],
                            "graph_rank_with_context": mode == "graph",
                        },
                    )
                    for index, doc_id in enumerate(new_ids[:budget])
                )
            graph_ms = round(1000 * (perf_counter() - started))

        return {
            "documents": [replace(doc, embedding=None, sparse_embedding=None) for doc in documents],
            "candidate_count": len(documents),
            "embed_ms": embed_ms,
            "search_ms": search_ms,
            "graph_ms": graph_ms,
            "graph_candidate_count": graph_candidate_count,
            "graph_seed_count": graph_stats.seed_count,
            "graph_edge_count": graph_stats.edge_count,
            "graph_new_candidate_count": graph_new,
        }


@component
class VectorVisibilityHydrator:
    """在 PostgreSQL 再次核验活动版本，并填充可见文本块的父块内容。"""

    def __init__(self, platform: Platform):
        self._platform = platform

    @component.output_types(
        documents=list[VectorPipelineDocument],
        visible_count=int,
        parent_hydrated=bool,
        visibility_ms=int,
    )
    def run(
        self,
        documents: list[VectorPipelineDocument],
        user_id: str,
        include_parent: bool = True,
    ) -> dict[str, Any]:  # pragma: no cover - 异步流水线使用 run_async。
        raise NotImplementedError("Run VectorVisibilityHydrator inside the Vector pipeline")

    @component.output_types(
        documents=list[VectorPipelineDocument],
        visible_count=int,
        parent_hydrated=bool,
        visibility_ms=int,
    )
    async def run_async(
        self,
        documents: list[VectorPipelineDocument],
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
        parsed_docs: list[tuple[VectorPipelineDocument, UUID, int, UUID, UUID]] = []
        paths_by_chunk: dict[UUID, list[tuple[UUID, int, UUID]]] = {}
        for doc in documents:
            try:
                doc_id = UUID(str(doc.meta["doc_id"]))
                version = int(doc.meta["version"])
                chunk_id = UUID(str(doc.meta["chunk_id"]))
                parent_id = UUID(str(doc.meta["parent_id"]))
            except (KeyError, ValueError, TypeError):
                continue
            candidates.append((doc_id, version, chunk_id))
            path = [
                (UUID(step["doc_id"]), step["version"], UUID(step["chunk_id"]))
                for step in doc.meta.get("graph_path", [])
            ]
            paths_by_chunk[chunk_id] = path
            candidates.extend(path)
            parsed_docs.append((doc, doc_id, version, chunk_id, parent_id))

        async with self._platform.sessions() as session:
            allowed = await visible_chunk_ids(session, user_id, candidates)
            visible_docs = [
                (doc, doc_id, version, parent_id)
                for doc, doc_id, version, chunk_id, parent_id in parsed_docs
                if chunk_id in allowed
                and all(edge_chunk in allowed for _, _, edge_chunk in paths_by_chunk[chunk_id])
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

        result: list[VectorPipelineDocument] = []
        for doc, doc_id, version, parent_id in visible_docs:
            meta = dict(doc.meta)
            parent = parents_by_key.get((doc_id, version, parent_id))
            if parent is not None:
                meta["parent_content"] = parent.content
                meta["parent_locator"] = parent.locator
            result.append(
                VectorPipelineDocument(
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
    """对可见结果做可选的重排，再按数量与最低分数截取。"""

    def __init__(self, reranker: VectorRerankClient):
        self._reranker = reranker
        self._ranker = MetaFieldRanker(meta_field="rerank_score")

    @staticmethod
    def _ranking_text(
        document: VectorPipelineDocument, by_id: dict[str, VectorPipelineDocument]
    ) -> str:
        """把已核验的路径随条款送入模型，原文和引用标识保持不变。"""
        content = document.content or ""
        path = document.meta.get("graph_path") or []
        if not path or not document.meta.get("graph_rank_with_context", True):
            return content
        context = ["Verified evidence path / 已核验的证据路径"]
        for step in path:
            relation = graph_predicate(step["relation"])
            context.append(f"{step['entity_key']} {relation} {step['related_key']}")
            if quote := step.get("evidence_quote"):
                context.append(quote)
            bridge = by_id.get(step["chunk_id"])
            if bridge is not None and bridge.id != document.id and bridge.content:
                context.append(bridge.content[:320])
        return "\n".join([*context, "Evidence / 原文", content])

    @component.output_types(
        documents=list[VectorPipelineDocument],
        rerank_applied=bool,
        rerank_ms=int,
        warnings=list[str],
    )
    def run(
        self,
        query: str,
        documents: list[VectorPipelineDocument],
        top_k: int = DEFAULT_TOP_K,
        use_rerank: bool = DEFAULT_USE_RERANK,
        min_score: float | None = None,
    ) -> dict[str, Any]:  # pragma: no cover - 异步流水线使用 run_async。
        raise NotImplementedError("Run VectorReranker inside the Vector pipeline")

    @component.output_types(
        documents=list[VectorPipelineDocument],
        rerank_applied=bool,
        rerank_ms=int,
        warnings=list[str],
    )
    async def run_async(
        self,
        query: str,
        documents: list[VectorPipelineDocument],
        top_k: int = DEFAULT_TOP_K,
        use_rerank: bool = DEFAULT_USE_RERANK,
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
                    by_id = {doc.id: doc for doc in documents}
                    texts = [self._ranking_text(doc, by_id) for doc in documents]
                    ranked = await self._reranker.rerank(query, texts, top_n=len(documents))
                    if not ranked:
                        raise VectorError("rerank_unavailable", "Vector rerank returned no scores")
                    scored = [
                        replace(documents[idx], meta={**documents[idx].meta, "rerank_score": score})
                        for idx, score in ranked
                    ]
                    by_id = {doc.id: doc for doc in scored}
                    ranking = self._ranker.run(documents=scored, top_k=top_k)["documents"]
                    ordered = [by_id[doc.id] for doc in ranking]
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
