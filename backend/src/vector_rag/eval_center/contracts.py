"""定义评测请求、逐题结果和运行追踪的数据结构。"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from ..api_support import Input
from ..rag.contracts import DEFAULT_USE_RERANK, VectorSearchFilters
from ..rag.graph_schema import GraphTraversalOptions

VectorTraceKind = Literal[
    "rag_search",
    "rag_answer",
    "rag_stream",
    "agent_chat",
    "agent_stream",
    "eval_run",
    "sql_query",
]
VectorEvalTarget = Literal["rag", "agent", "version_gate"]


class VectorSpanRecord(BaseModel):
    """一条符合 OpenInference 约定的运行子步骤。"""

    span_name: str
    component: str
    openinference_kind: str = "CHAIN"
    status: Literal["ok", "error", "blocked"] = "ok"
    start_ms: int = 0
    duration_ms: int = 0
    attributes: dict[str, Any] = Field(default_factory=dict)


class VectorTraceSummary(BaseModel):
    """当前账户的轨迹摘要，用于监控表格和 SSE 推送。"""

    trace_id: UUID
    otel_trace_id: str
    kind: str
    status: str
    session_id: str | None = None
    mode: str | None = None
    query: str
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    citation_count: int = 0
    invalid_citation_count: int = 0
    tool_count: int = 0
    scores: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime | None = None


class VectorTraceDetail(VectorTraceSummary):
    """包含全部子步骤的运行轨迹。"""

    spans: list[VectorSpanRecord] = Field(default_factory=list)


class VectorTelemetrySummaryResponse(BaseModel):
    """从 PostgreSQL 的 vector_traces 汇总运行和质量指标。"""

    window_hours: int
    total_traces: int = 0
    success_rate: float = 0.0
    avg_latency_ms: float = 0.0
    p50_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    total_tokens: int = 0
    avg_citation_accuracy: float = 0.0
    avg_overall_score: float = 0.0
    invalid_citation_traces: int = 0
    tool_calls_total: int = 0
    by_kind: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)
    recent_traces: list[VectorTraceSummary] = Field(default_factory=list)


class VectorEvalCaseInput(Input):
    """单条评测问题，可附参考答案、检索目标、拒答或对抗场景标记。"""

    question: str = Field(min_length=1, max_length=2000)
    answer_mode: Literal["answer", "verify_claim"] = "answer"
    expected_quotes: dict[UUID, list[str]] = Field(default_factory=dict, max_length=20)

    ground_truth: str | None = Field(default=None, max_length=4000)
    expected_keywords: list[str] = Field(default_factory=list, max_length=20)
    expected_paths: list[str] = Field(default_factory=list, max_length=20)
    expected_doc_ids: list[UUID] = Field(default_factory=list, max_length=20)
    expect_refusal: bool = False
    is_adversarial: bool = False
    forbidden_substrings: list[str] = Field(default_factory=list, max_length=20)
    mode: str = "hybrid"
    use_rerank: bool = DEFAULT_USE_RERANK
    rewrite_query: bool = False
    filters: VectorSearchFilters | None = None
    graph_options: GraphTraversalOptions | None = None

    @model_validator(mode="after")
    def validate_question(self):
        if self.expected_quotes and (
            self.answer_mode != "verify_claim"
            or any(
                not quotes or any(not quote.strip() for quote in quotes)
                for quotes in self.expected_quotes.values()
            )
        ):
            raise ValueError("标准证据句仅用于事实核验，且不能为空")
        if not self.question.strip():
            raise ValueError("Evaluation question must not be blank")
        return self


class VectorEvalThresholds(Input):
    """批量评测及文档发布条件使用的判定阈值。"""

    min_overall_score: float = Field(default=0.6, ge=0.0, le=1.0)
    min_citation_accuracy: float = Field(default=0.7, ge=0.0, le=1.0)
    min_context_coverage: float = Field(default=0.35, ge=0.0, le=1.0)
    min_faithfulness: float | None = Field(default=None, ge=0.0, le=1.0)


class VectorEvalRunRequest(Input):
    """对正在运行的 Vector 检索或 Agent 执行一批评测。"""

    name: str = Field(default="Vector Evaluation Run", min_length=1, max_length=200)
    target: Literal["rag", "agent"] = "rag"
    cases: list[VectorEvalCaseInput] = Field(min_length=1, max_length=50)
    thresholds: VectorEvalThresholds = Field(default_factory=VectorEvalThresholds)
    use_llm_judge: bool = False
    async_run: bool = False


class VectorEvalDatasetInput(Input):
    """创建一份可用于重复实验的评测数据集快照。"""

    name: str = Field(min_length=1, max_length=200)
    target: Literal["rag", "agent"] = "rag"
    cases: list[VectorEvalCaseInput] = Field(min_length=1, max_length=50)


class VectorEvalDatasetDetail(VectorEvalDatasetInput):
    """返回当前账户的数据集及其不可变标识。"""

    id: UUID


class VectorEvalDatasetRunInput(Input):
    """在同一份样本上选择基准或图检索配置运行实验。"""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    use_llm_judge: bool = False
    use_graph: bool | None = None


class VectorVersionGateRequest(Input):
    """评测处于 evaluating 状态的文档版本，可根据结果发布或拒绝。"""

    name: str | None = Field(default=None, max_length=200)
    cases: list[VectorEvalCaseInput] = Field(default_factory=list, max_length=20)
    thresholds: VectorEvalThresholds = Field(default_factory=VectorEvalThresholds)
    use_llm_judge: bool = False
    auto_decide: bool = True


class PhoenixEvalRunRequest(Input):
    """在已配置的数据集版本上提交实验。"""

    engine: Literal["phoenix"]
    dataset_version_id: str = Field(min_length=1, max_length=100)
    name: str = Field(default="Vector Agent regression", min_length=1, max_length=140)


class PhoenixEvalDataset(BaseModel):
    id: str
    name: str
    version_id: str
    sample_count: int


class PhoenixEvalExperiment(BaseModel):
    dataset_id: str
    dataset_version_id: str
    experiment_id: str | None = None


class VectorEvalSampleResult(BaseModel):
    """单个样本的输出、召回上下文、轨迹和明细指标。"""

    question: str
    answer: str
    ground_truth: str | None = None
    contexts: list[str] = Field(default_factory=list)
    status: str = "succeeded"
    latency_ms: int = 0
    citation_count: int = 0
    invalid_citations: list[str] = Field(default_factory=list)
    scores: dict[str, float] = Field(default_factory=dict)
    passed: bool = False
    trace_id: str | None = None


class VectorEvalRunSummary(BaseModel):
    """已保存的评测运行摘要。"""

    eval_id: UUID
    dataset_id: UUID | None = None
    name: str
    target: str
    doc_id: UUID | None = None
    version: int | None = None
    status: str
    sample_count: int = 0
    passed_count: int = 0
    gate_passed: bool | None = None
    metrics: dict[str, float] = Field(default_factory=dict)
    thresholds: dict[str, Any] = Field(default_factory=dict)
    gate_decision: dict[str, Any] | None = None
    phoenix: PhoenixEvalExperiment | None = None
    error_code: str | None = None
    created_at: datetime | None = None
    finished_at: datetime | None = None


class VectorEvalRunDetail(VectorEvalRunSummary):
    """完整的评测记录，包含逐样本结果。"""

    samples: list[VectorEvalSampleResult] = Field(default_factory=list)


class VectorEvalCompareMetric(BaseModel):
    """比较基准组 A 与候选组 B 在单个指标上的差值。"""

    metric: str
    value_a: float | None = None
    value_b: float | None = None
    delta: float | None = None
    pct_change: float | None = None
    improved: bool | None = None


class VectorEvalCompareResponse(BaseModel):
    """两轮已保存评测的对照报告。"""

    run_a: VectorEvalRunSummary
    run_b: VectorEvalRunSummary
    comparisons: list[VectorEvalCompareMetric] = Field(default_factory=list)
    improved_metrics: list[str] = Field(default_factory=list)
    regressed_metrics: list[str] = Field(default_factory=list)


class VectorEvalCapabilitiesResponse(BaseModel):
    """评测及运行追踪能力的公开摘要。"""

    engine: str = "Vector Eval & Observability"
    ragas_version: str
    telemetry_enabled: bool
    phoenix_enabled: bool
    phoenix_endpoint: str | None = None
    phoenix_project_name: str
    live_stream_endpoint: str = "/v1/eval/telemetry/stream"
    metrics: list[str]
    targets: list[VectorEvalTarget]
