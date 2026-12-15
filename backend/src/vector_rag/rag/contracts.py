"""定义检索请求、证据、引用和运行轨迹的数据结构。"""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from ..api_support import Input
from .graph_schema import GraphPolarity, GraphTraversalOptions

DEFAULT_TOP_K = 10
DEFAULT_CANDIDATE_K = 50
DEFAULT_USE_RERANK = True

VectorRetrievalMode = Literal["hybrid", "dense", "sparse", "hybrid_graph", "graph"]
VectorSourceType = Literal["file", "code", "database"]
VectorAnswerStatus = Literal["succeeded", "partial", "insufficient_evidence"]


class VectorEvidenceLocator(BaseModel):
    """保存导入时提取的原文位置。"""

    file_path: str
    heading: str | None = None
    page_number: int | None = None
    line_start: int = 1
    line_end: int = 1
    row_key: str | None = None


class VectorGraphStep(BaseModel):
    """记录图候选的关系路径和每一步的来源切片。"""

    entity_key: str
    related_key: str
    relation: str
    doc_id: UUID
    version: int
    chunk_id: UUID
    id: UUID | None = None
    entity_type: str | None = None
    related_type: str | None = None
    evidence_quote: str | None = None
    polarity: GraphPolarity | None = None
    qualifiers: dict[str, str] = Field(default_factory=dict)
    traversal_direction: Literal["outgoing", "incoming"] = "outgoing"


class VectorFactRelation(BaseModel):
    """按正文引用出现顺序从 1 编号，记录该处事实与当前来源的关系。"""

    citation_index: int = Field(ge=1)
    verdict: Literal["SUPPORT", "CONTRADICT", "INSUFFICIENT"]
    sentence_ids: list[str]


class VectorEvidence(BaseModel):
    """统一检索证据结构，隐藏检索引擎和向量库内部类型。"""

    ref_id: str
    chunk_id: UUID
    parent_id: UUID
    doc_id: UUID
    source_id: UUID
    source_type: VectorSourceType
    version: int
    score: float
    rerank_score: float | None = None
    content: str
    parent_content: str | None = None
    core_excerpt: str | None = Field(default=None, exclude=True)
    evidence_quotes: list[str] = Field(default_factory=list, description="独立核验选中的原文句子")
    claim_verdict: Literal["SUPPORT", "CONTRADICT"] | None = None
    claim_confidence: float | None = Field(default=None, ge=0, le=1)
    fact_relations: list[VectorFactRelation] = Field(default_factory=list)
    locator: VectorEvidenceLocator
    parent_locator: VectorEvidenceLocator | None = None
    graph_path: list[VectorGraphStep] = Field(default_factory=list)


class VectorSearchFilters(Input):
    """在向量检索前按当前账户进一步筛选候选。"""

    source_ids: list[UUID] | None = Field(default=None, max_length=50)
    source_types: list[VectorSourceType] | None = Field(default=None, max_length=3)
    doc_ids: list[UUID] | None = Field(default=None, max_length=100)


class VectorRelationshipInput(Input):
    """以现有发布切片为证据登记一条有向业务关系。"""

    entity_key: str = Field(
        min_length=1, max_length=160, pattern=r"^[A-Za-z0-9]+(?:[-_.:/][A-Za-z0-9]+)*$"
    )
    related_key: str = Field(
        min_length=1, max_length=160, pattern=r"^[A-Za-z0-9]+(?:[-_.:/][A-Za-z0-9]+)*$"
    )
    relation: Literal[
        "order_contract", "order_supplier", "contract_clause", "document_reference", "foreign_key"
    ]
    entity_aliases: list[Annotated[str, Field(min_length=2, max_length=160)]] | None = Field(
        default=None, max_length=12
    )
    doc_id: UUID
    version: int = Field(ge=1)
    chunk_id: UUID


class VectorRelationshipBatch(Input):
    """保存一批已核实的关系。重复提交同一关系不会创建副本。"""

    relationships: list[VectorRelationshipInput] = Field(min_length=1, max_length=100)


class VectorSearchRequest(Input):
    """文本、混合和独立图检索的输入参数。"""

    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=DEFAULT_TOP_K, ge=1, le=50)
    candidate_k: int = Field(default=DEFAULT_CANDIDATE_K, ge=1, le=100)
    hybrid_prefetch_k: int | None = Field(
        default=None,
        ge=1,
        le=200,
        description="混合检索每路预取深度。默认 candidate_k",
    )
    mode: VectorRetrievalMode = "hybrid"
    use_rerank: bool = DEFAULT_USE_RERANK
    include_parent: bool = True
    rewrite_query: bool = False
    min_score: float | None = Field(default=None, ge=0.0)
    filters: VectorSearchFilters | None = None
    graph_options: GraphTraversalOptions | None = None
    graph_candidate_k: int = Field(default=8, ge=0, le=32)

    @model_validator(mode="after")
    def validate_bounds(self):
        if not self.query.strip():
            raise ValueError("Query must not be blank")
        if self.candidate_k < self.top_k:
            self.candidate_k = self.top_k
        if self.hybrid_prefetch_k is not None and self.hybrid_prefetch_k < self.candidate_k:
            raise ValueError("Hybrid prefetch must be at least candidate_k")
        return self


class VectorRetrievalTrace(BaseModel):
    """单次运行的检索统计与各阶段耗时。"""

    original_query: str
    effective_query: str
    mode: VectorRetrievalMode
    candidate_count: int
    visible_count: int
    returned_count: int
    rerank_applied: bool
    parent_hydrated: bool
    rewrite_ms: int = 0
    embed_ms: int = 0
    search_ms: int = 0
    graph_ms: int = 0
    graph_candidate_count: int = 0
    graph_seed_count: int = 0
    graph_edge_count: int = 0
    graph_new_candidate_count: int = 0
    visibility_ms: int = 0
    rerank_ms: int = 0
    total_ms: int = 0


class VectorSearchResponse(BaseModel):
    """HTTP、MCP 及评测共用的检索结果结构。"""

    query: str
    effective_query: str
    evidences: list[VectorEvidence]
    trace: VectorRetrievalTrace
    warnings: list[str] = Field(default_factory=list)


class VectorCitation(BaseModel):
    """从回答中提取并经核验的证据引用。"""

    ref_id: str
    chunk_id: UUID
    doc_id: UUID
    version: int
    locator: VectorEvidenceLocator


class VectorAnswerRequest(VectorSearchRequest):
    """使用检索证据生成回答所需的请求参数。"""

    system_prompt: str | None = Field(default=None, max_length=4000)
    max_tokens: int | None = Field(default=None, ge=64, le=8192)
    temperature: float = Field(default=0.1, ge=0.0, le=1.5)
    strict_citations: bool = True
    answer_mode: Literal["answer", "verify_claim"] = "answer"


class VectorTokenUsage(BaseModel):
    """上游服务报告的模型词元用量。"""

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


def add_usage(*items: VectorTokenUsage) -> VectorTokenUsage:
    """累加上游已报告的生成与校验用量，保留未知字段。"""
    totals = {}
    for field in VectorTokenUsage.model_fields:
        values = [value for item in items if (value := getattr(item, field)) is not None]
        totals[field] = sum(values) if values else None
    return VectorTokenUsage(**totals)


class VectorAnswerResponse(BaseModel):
    """基于检索证据生成的回答，附核验引用和检索轨迹。"""

    status: VectorAnswerStatus
    query: str
    effective_query: str
    answer: str
    citations: list[VectorCitation]
    invalid_citations: list[str] = Field(default_factory=list)
    evidences: list[VectorEvidence]
    trace: VectorRetrievalTrace
    usage: VectorTokenUsage = Field(default_factory=VectorTokenUsage)
    warnings: list[str] = Field(default_factory=list)
    initial_evidences: list[VectorEvidence] | None = Field(default=None, exclude=True)


class VectorCapabilitiesResponse(BaseModel):
    """检索引擎的公开能力摘要，省略凭据。"""

    engine: str = "Vector RAG"
    collection: str
    embedding_model: str
    dense_dimensions: int
    retrieval_modes: list[VectorRetrievalMode]
    rerank_enabled: bool
    rerank_model: str | None = None
    fact_verifier_enabled: bool = False
    llm_enabled: bool
    llm_model: str | None = None
    pipeline_components: list[str]
