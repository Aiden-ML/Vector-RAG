"""Typed contracts for Vector Evaluation Platform (Ragas) and Full-Link Real-Time Telemetry."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from ..api_support import Input
from ..rag.contracts import VectorSearchFilters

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
    """One child span inside a full-link Vector execution trace (OpenInference aligned)."""

    span_name: str
    component: str
    openinference_kind: str = "CHAIN"
    status: Literal["ok", "error", "blocked"] = "ok"
    start_ms: int = 0
    duration_ms: int = 0
    attributes: dict[str, Any] = Field(default_factory=dict)


class VectorTraceSummary(BaseModel):
    """Owner-scoped trace summary row for real-time monitoring tables and SSE streams."""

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
    """Full-link trace with complete child span waterfall."""

    spans: list[VectorSpanRecord] = Field(default_factory=list)


class VectorTelemetrySummaryResponse(BaseModel):
    """Live operational and semantic KPIs aggregated from PostgreSQL vector_traces."""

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
    """One evaluation question + optional ground truth, IR targets, refusal or adversarial flags."""

    question: str = Field(min_length=1, max_length=2000)
    ground_truth: str | None = Field(default=None, max_length=4000)
    expected_keywords: list[str] = Field(default_factory=list, max_length=20)
    expected_paths: list[str] = Field(default_factory=list, max_length=20)
    expected_doc_ids: list[UUID] = Field(default_factory=list, max_length=20)
    expect_refusal: bool = False
    is_adversarial: bool = False
    forbidden_substrings: list[str] = Field(default_factory=list, max_length=20)
    mode: str = "hybrid"
    use_rerank: bool = False
    rewrite_query: bool = False
    filters: VectorSearchFilters | None = None

    @model_validator(mode="after")
    def validate_question(self):
        if not self.question.strip():
            raise ValueError("Evaluation question must not be blank")
        return self


class VectorEvalThresholds(Input):
    """Pass/fail thresholds enforced by Ragas/TrustRAG evaluations and version gates."""

    min_overall_score: float = Field(default=0.6, ge=0.0, le=1.0)
    min_citation_accuracy: float = Field(default=0.7, ge=0.0, le=1.0)
    min_context_coverage: float = Field(default=0.35, ge=0.0, le=1.0)
    min_faithfulness: float | None = Field(default=None, ge=0.0, le=1.0)


class VectorEvalRunRequest(Input):
    """Request to run a Ragas + TrustRAG evaluation batch against live Vector RAG or Agent."""

    name: str = Field(default="Vector Evaluation Run", min_length=1, max_length=200)
    target: Literal["rag", "agent"] = "rag"
    cases: list[VectorEvalCaseInput] = Field(min_length=1, max_length=50)
    thresholds: VectorEvalThresholds = Field(default_factory=VectorEvalThresholds)
    use_llm_judge: bool = False
    async_run: bool = False


class VectorVersionGateRequest(Input):
    """Evaluate a staged 'evaluating' document version and optionally publish/reject it."""

    name: str | None = Field(default=None, max_length=200)
    cases: list[VectorEvalCaseInput] = Field(default_factory=list, max_length=20)
    thresholds: VectorEvalThresholds = Field(default_factory=VectorEvalThresholds)
    use_llm_judge: bool = False
    auto_decide: bool = True


class PhoenixEvalRunRequest(Input):
    """Queue an experiment against the configured, versioned Phoenix dataset."""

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
    """Per-sample output, retrieved contexts, trace link, and metric breakdown."""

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
    """Persisted evaluation run summary."""

    eval_id: UUID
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
    """Full evaluation run including per-sample diagnostics."""

    samples: list[VectorEvalSampleResult] = Field(default_factory=list)


class VectorEvalCompareMetric(BaseModel):
    """Delta comparison for one metric between baseline run A and candidate run B."""

    metric: str
    value_a: float | None = None
    value_b: float | None = None
    delta: float | None = None
    pct_change: float | None = None
    improved: bool | None = None


class VectorEvalCompareResponse(BaseModel):
    """A/B comparison report between two persisted Vector evaluation runs."""

    run_a: VectorEvalRunSummary
    run_b: VectorEvalRunSummary
    comparisons: list[VectorEvalCompareMetric] = Field(default_factory=list)
    improved_metrics: list[str] = Field(default_factory=list)
    regressed_metrics: list[str] = Field(default_factory=list)


class VectorEvalCapabilitiesResponse(BaseModel):
    """Public capability summary of Vector Evaluation & Observability Platform."""

    engine: str = "Vector Eval & Observability (Ragas + OpenTelemetry + Arize Phoenix)"
    ragas_version: str
    telemetry_enabled: bool
    phoenix_enabled: bool
    phoenix_endpoint: str | None = None
    phoenix_project_name: str
    live_stream_endpoint: str = "/v1/eval/telemetry/stream"
    metrics: list[str]
    targets: list[VectorEvalTarget]
