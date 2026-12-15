"""定位图起点，逐跳筛选当前账户可见的关系证据。"""

import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from qdrant_client.http.exceptions import ApiException
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from ..core.errors import VectorError
from ..core.visibility import visible_chunk_ids
from ..models import Document, DocVersion, RagRelationship, Source
from ..platform import Platform
from .clients import VectorRerankClient
from .contracts import VectorGraphStep, VectorRelationshipInput, VectorSearchFilters
from .graph_schema import GraphTraversalOptions

ENTITY_PATTERN = r"[A-Za-z0-9]+(?:[-_.:/][A-Za-z0-9]+)*"
MAX_SEEDS = 24
MAX_ALIAS_ROWS = 128
MAX_HOP_EDGES = 16
SEMANTIC_SEED_MARGIN = 0.05
MIN_ENTITY_SIMILARITY = 0.72
EXTRACTED_RELATION_PREFIX = "fact:"
RELATION_ENDPOINTS = {
    "order_contract": ("order", "contract"),
    "order_supplier": ("order", "supplier"),
    "contract_clause": ("contract", "clause"),
    "document_reference": ("document", "document"),
    "foreign_key": ("record", "record"),
}
RELATION_HINTS = {
    "order_contract": ("contract", "合同"),
    "order_supplier": ("supplier", "vendor", "供应商"),
    "contract_clause": ("clause", "payment", "条款", "付款"),
    "document_reference": ("document", "reference", "文档", "引用"),
    "foreign_key": ("record", "row", "记录"),
}
GENERIC_ENTITIES = frozenset(
    "entity gene disease pathway process protein system data study case group treatment "
    "effect factor result method movement absence presence record document".split()
) | {"实体", "基因", "疾病", "通路", "系统", "数据", "结果", "文档", "记录", "研究"}


@dataclass
class GraphSearchStats:
    """记录图入口和参与遍历的边数，供独立评测和追踪使用。"""

    seed_count: int = 0
    edge_count: int = 0


def normalize_entity(text: str) -> str:
    """统一实体键、查询和证据的大小写及空白。"""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _endpoint_types(relation: str) -> tuple[str, str]:
    return RELATION_ENDPOINTS.get(relation, ("entity", "entity"))


def _edge_endpoints(edge: RagRelationship) -> tuple[tuple[str, str], tuple[str, str]]:
    subject_type, object_type = _endpoint_types(edge.relation)
    return (
        (edge.entity_key, edge.entity_type or subject_type),
        (edge.related_key, edge.related_type or object_type),
    )


def _specific_entity(text: str) -> bool:
    return len(text) >= 2 and text not in GENERIC_ENTITIES


async def _query_concepts(
    platform: Platform, query: str, options: GraphTraversalOptions
) -> list[str]:
    if options.concepts:
        return list(dict.fromkeys(options.concepts))
    if platform.settings.graph_query_grounding_enabled:
        try:
            output, _ = await platform.rag.llm.complete(
                [
                    {
                        "role": "system",
                        "content": (
                            "Identify up to four specific named entities or domain concepts in the "
                            "question for graph lookup. Preserve identifiers and specific phrases. "
                            "Do not answer the question or generate new facts. Return JSON with a "
                            "concepts array of strings. Omit generic words."
                        ),
                    },
                    {"role": "user", "content": query},
                ],
                max_tokens=200,
                temperature=0,
                json_object=True,
            )
            parsed = GraphTraversalOptions(concepts=json.loads(output)["concepts"])
            return list(
                dict.fromkeys(c for c in parsed.concepts if _specific_entity(normalize_entity(c)))
            )
        except (ValueError, KeyError, TypeError, VectorError):
            pass
    return [query]


async def _entity_neighbors(
    platform: Platform,
    user_id: str,
    query: str,
    options: GraphTraversalOptions,
    filters: VectorSearchFilters | None,
    query_vector: list[float] | None,
) -> list[tuple[str, str]]:
    concepts = await _query_concepts(platform, query, options)
    if not concepts:
        return []
    scoped: dict[str, list[str]] = {"entity_type": options.seed_types}
    if options.direction != "both":
        scoped["roles"] = [options.direction]
    if filters:
        scoped.update(
            doc_id=[str(value) for value in filters.doc_ids or []],
            source_id=[str(value) for value in filters.source_ids or []],
            source_type=list(filters.source_types or []),
        )
    vectors = (
        [query_vector]
        if concepts == [query] and query_vector is not None
        else await platform.embedding.embed(concepts)
    )
    selected = []
    for concept, vector in zip(concepts, vectors, strict=True):
        matches = await platform.graph_entities.search(
            vector, user_id, platform.embedding.profile, scoped=scoped, limit=24
        )
        distinct: dict[tuple[str, str], tuple[str, float]] = {}
        for name, kind, label, score in matches:
            if _specific_entity(name) and score >= MIN_ENTITY_SIMILARITY:
                distinct.setdefault((name, kind), (label, score))
        ranked = list(distinct)
        if not ranked:
            continue
        best = ranked[0]
        best_label, best_score = distinct[best]
        if _mentions(normalize_entity(concept), best_label) or (
            len(ranked) == 1 or best_score - distinct[ranked[1]][1] >= SEMANTIC_SEED_MARGIN
        ):
            selected.append(best)
    return list(dict.fromkeys(selected))[:MAX_SEEDS]


def graph_predicate(relation: str) -> str:
    """把存储的谓词名称转换为适合模型阅读的文本。"""
    return relation.removeprefix(EXTRACTED_RELATION_PREFIX).replace("_", " ")


def _mentions(query: str, alias: str) -> bool:
    """对带空格分词的别名检查边界，允许中文别名与问句直接相连。"""
    pattern = re.escape(alias)
    if alias[0].isascii():
        pattern = r"(?<![a-z0-9])" + pattern
    if alias[-1].isascii():
        pattern += r"(?![a-z0-9])"
    return re.search(pattern, query) is not None


async def save_relationships(
    platform: Platform, user_id: str, relationships: list[VectorRelationshipInput]
) -> int:
    """登记调用方确认的关系。所有证据必须属于当前账户的活动发布版本。"""
    async with platform.sessions.begin() as session:
        candidates = {(edge.doc_id, edge.version, edge.chunk_id) for edge in relationships}
        for candidate in candidates:
            if not await visible_chunk_ids(session, user_id, [candidate]):
                raise VectorError("relationship_evidence_not_found", "Evidence not found", 404)
        rows = [
            {
                **edge.model_dump(exclude={"entity_aliases"}),
                "entity_key": edge.entity_key.lower(),
                "related_key": edge.related_key.lower(),
                "user_id": user_id,
                "entity_aliases": list(
                    dict.fromkeys(
                        alias
                        for value in edge.entity_aliases or []
                        if 2 <= len(alias := normalize_entity(value)) <= 160
                    )
                ),
            }
            for edge in relationships
        ]
        statement = (
            insert(RagRelationship)
            .values(rows)
            .on_conflict_do_nothing(
                index_elements=["user_id", "entity_key", "related_key", "relation", "chunk_id"]
            )
        )
        created = list(await session.scalars(statement.returning(RagRelationship.id)))
        for edge, row in zip(relationships, rows, strict=True):
            if edge.entity_aliases is not None:
                await session.execute(
                    update(RagRelationship)
                    .where(
                        RagRelationship.user_id == user_id,
                        RagRelationship.entity_key == row["entity_key"],
                        RagRelationship.related_key == row["related_key"],
                        RagRelationship.relation == edge.relation,
                        RagRelationship.doc_id == edge.doc_id,
                        RagRelationship.version == edge.version,
                        RagRelationship.chunk_id == edge.chunk_id,
                        RagRelationship.entity_aliases != row["entity_aliases"],
                    )
                    .values(entity_aliases=row["entity_aliases"])
                )
        return len(created)


async def find_graph_chunks(
    platform: Platform,
    user_id: str,
    query: str,
    filters: VectorSearchFilters | None,
    limit: int,
    *,
    semantic_candidates: dict[UUID, float] | None = None,
    edge_ranker: VectorRerankClient | None = None,
    options: GraphTraversalOptions | None = None,
    query_vector: list[float] | None = None,
    stats: GraphSearchStats | None = None,
) -> dict[UUID, list[VectorGraphStep]]:
    """沿有向关系查至多两跳，按关系相关性选边并返回可回溯的切片路径。"""
    options = options or GraphTraversalOptions()
    stats = stats if stats is not None else GraphSearchStats()
    original_query, query = query, normalize_entity(query)
    seeds = list(
        dict.fromkeys(
            token for token in re.findall(ENTITY_PATTERN, query) if _specific_entity(token)
        )
    )[:MAX_SEEDS]
    edge_limit = min(MAX_HOP_EDGES, max(1, limit // 2))
    # 即使最终只返回一个切片，也为第二跳保留查找预算。
    path_budget = max(2, limit)
    visited: set[tuple[str, str]] = set()
    found: dict[UUID, list[VectorGraphStep]] = {}
    intent_matches = {
        relation: sum(hint in query for hint in hints) for relation, hints in RELATION_HINTS.items()
    }
    preferred = [relation for relation, count in intent_matches.items() if count]
    statement = (
        select(RagRelationship)
        .join(
            Document,
            and_(
                Document.user_id == RagRelationship.user_id,
                Document.id == RagRelationship.doc_id,
                Document.active_version == RagRelationship.version,
            ),
        )
        .join(
            DocVersion,
            and_(
                DocVersion.user_id == RagRelationship.user_id,
                DocVersion.doc_id == RagRelationship.doc_id,
                DocVersion.version == RagRelationship.version,
            ),
        )
        .join(Source, and_(Source.user_id == Document.user_id, Source.id == Document.source_id))
        .where(
            RagRelationship.user_id == user_id,
            Document.deleted_at.is_(None),
            DocVersion.status == "published",
            Source.is_deleted.is_(False),
            (
                RagRelationship.relation.in_(RELATION_ENDPOINTS)
                | RagRelationship.relation.startswith(EXTRACTED_RELATION_PREFIX)
            ),
        )
        .order_by(
            RagRelationship.relation.in_(preferred).desc(),
            RagRelationship.entity_key,
            RagRelationship.related_key,
            RagRelationship.id,
        )
    )
    if filters:
        if filters.doc_ids:
            statement = statement.where(Document.id.in_(filters.doc_ids))
        if filters.source_ids:
            statement = statement.where(Source.id.in_(filters.source_ids))
        if filters.source_types:
            statement = statement.where(Source.kind.in_(filters.source_types))

    async with platform.sessions() as session:

        def typed(endpoints):
            return not options.seed_types or endpoints[1] in options.seed_types

        # 明确编号优先。泛词只有作为具体别名的一部分时才可作为入口。
        seed_statement = (
            RagRelationship.entity_key.in_(seeds)
            if options.direction == "outgoing"
            else RagRelationship.related_key.in_(seeds)
            if options.direction == "incoming"
            else or_(RagRelationship.entity_key.in_(seeds), RagRelationship.related_key.in_(seeds))
        )
        seed_rows = await session.scalars(statement.where(seed_statement).limit(MAX_ALIAS_ROWS))
        frontier = {}
        for edge in seed_rows:
            left, right = _edge_endpoints(edge)
            if options.direction != "incoming" and left[0] in seeds and typed(left):
                frontier[left] = []
            if options.direction != "outgoing" and right[0] in seeds and typed(right):
                frontier[right] = []
        if not frontier:
            # 显式编号已经存在但被可见性过滤时，禁止猜另一个实体。
            explicit_ids = [token for token in seeds if any(char.isdigit() for char in token)]
            if explicit_ids:
                outside_scope = await session.scalar(
                    select(RagRelationship.id)
                    .where(
                        RagRelationship.user_id == user_id,
                        or_(
                            RagRelationship.entity_key.in_(explicit_ids),
                            RagRelationship.related_key.in_(explicit_ids),
                        ),
                    )
                    .limit(1)
                )
                if outside_scope is not None:
                    return {}
            alias_filters = []
            for column in (
                (RagRelationship.entity_aliases,)
                if options.direction == "outgoing"
                else (RagRelationship.related_aliases,)
                if options.direction == "incoming"
                else (RagRelationship.entity_aliases, RagRelationship.related_aliases)
            ):
                alias = func.unnest(column).column_valued("alias", joins_implicitly=True)
                alias_filters.append(
                    select(1)
                    .where(func.strpos(query, alias) > 0)
                    .correlate(RagRelationship)
                    .exists()
                )
            matches = list(
                await session.scalars(
                    statement.where(or_(*alias_filters)).limit(MAX_ALIAS_ROWS + 1)
                )
            )
            if len(matches) > MAX_ALIAS_ROWS:
                return {}
            alias_targets: dict[str, set[tuple[str, str]]] = {}
            for edge in matches:
                left, right = _edge_endpoints(edge)
                for target, aliases, permitted in (
                    (left, edge.entity_aliases, options.direction != "incoming"),
                    (right, edge.related_aliases, options.direction != "outgoing"),
                ):
                    if permitted and typed(target):
                        for alias in aliases:
                            if _specific_entity(alias) and _mentions(query, alias):
                                alias_targets.setdefault(alias, set()).add(target)
            frontier = {
                next(iter(targets)): []
                for alias, targets in alias_targets.items()
                if len(targets) == 1
                and not any(
                    alias != longer and _mentions(longer, alias) for longer in alias_targets
                )
            }
            if not alias_targets:
                try:
                    frontier = {
                        endpoint: []
                        for endpoint in await _entity_neighbors(
                            platform, user_id, original_query, options, filters, query_vector
                        )
                    }
                except (VectorError, ApiException):
                    # 实体向量不可用时保留文字确定的图入口与文本候选。
                    pass
            if (
                not frontier
                and not alias_targets
                and semantic_candidates
                and not options.seed_types
                and options.direction == "outgoing"
            ):
                # 既有手工业务边保留文档种子兼容。独立图模式没有文档候选作入口。
                rows = list(
                    await session.scalars(
                        statement.where(
                            RagRelationship.relation.in_(RELATION_ENDPOINTS),
                            RagRelationship.chunk_id.in_(semantic_candidates),
                        ).limit(MAX_ALIAS_ROWS + 1)
                    )
                )
                ranked = {}
                for row in rows[:MAX_ALIAS_ROWS]:
                    key = _edge_endpoints(row)[0]
                    ranked[key] = max(ranked.get(key, 0.0), semantic_candidates[row.chunk_id])
                best = sorted(ranked, key=ranked.__getitem__, reverse=True)
                if (
                    len(rows) <= MAX_ALIAS_ROWS
                    and best
                    and (
                        len(best) == 1 or ranked[best[0]] - ranked[best[1]] >= SEMANTIC_SEED_MARGIN
                    )
                ):
                    frontier = {best[0]: []}

        frontier = dict(list(frontier.items())[:MAX_SEEDS])
        stats.seed_count = len(frontier)
        for hop in range(2):
            if not frontier or len(found) >= path_budget:
                break
            keys = {key for key, _ in frontier}
            selectors = []
            if options.direction != "incoming":
                selectors.append(RagRelationship.entity_key.in_(keys))
            if options.direction != "outgoing":
                selectors.append(RagRelationship.related_key.in_(keys))
            eligible = statement.where(or_(*selectors))
            if hop < len(options.predicates_by_hop) and (
                predicates := options.predicates_by_hop[hop]
            ):
                eligible = eligible.where(
                    RagRelationship.relation.in_(
                        [*predicates, *(EXTRACTED_RELATION_PREFIX + item for item in predicates)]
                    )
                )
            rows = await session.scalars(eligible.limit(min(max(4 * limit, 32), 200)))
            edges = []
            for edge in rows:
                left, right = _edge_endpoints(edge)
                direction: Literal["outgoing", "incoming"]
                if options.direction != "incoming" and left in frontier:
                    origin, target, direction = left, right, "outgoing"
                elif options.direction != "outgoing" and right in frontier:
                    origin, target, direction = right, left, "incoming"
                else:
                    continue
                if any(step.id == edge.id for step in frontier[origin]):
                    continue
                edges.append((edge, origin, target, direction))
            stats.edge_count += len(edges)
            if edge_ranker and edge_ranker.enabled and edges:
                labels = []
                for edge, origin, target, direction in edges:
                    predicate = graph_predicate(edge.relation)
                    phrase = (
                        f"{predicate} {target[0]}"
                        if direction == "outgoing"
                        else f"{target[0]} {predicate}"
                    )
                    context = edge.evidence_quote or origin[0]
                    labels.append(f"{phrase}\n{edge.polarity or ''} {context}")
                try:
                    ranking = await edge_ranker.rerank(original_query, labels, top_n=edge_limit)
                    edges = [
                        edges[index]
                        for index, score in ranking
                        if options.min_edge_score is None or score >= options.min_edge_score
                    ]
                except VectorError:
                    if options.min_edge_score is not None:
                        break
                    edge_ranker = None
            elif options.min_edge_score is not None:
                break

            next_frontier = {}
            for edge, origin, target, direction in edges[:edge_limit]:
                step = VectorGraphStep.model_validate(edge, from_attributes=True)
                step.traversal_direction = direction
                next_path = [*frontier[origin], step]
                found.setdefault(edge.chunk_id, next_path)
                if _specific_entity(target[0]):
                    next_frontier.setdefault(target, next_path)
                if len(found) == path_budget:
                    break
            visited.update(frontier)
            frontier = {
                target: path for target, path in next_frontier.items() if target not in visited
            }
    # 优先返回直接回答查询意图的末端证据，桥接切片仍随路径回传。
    return dict(
        sorted(
            found.items(),
            key=lambda item: intent_matches.get(item[1][-1].relation, 0),
            reverse=True,
        )
    )
