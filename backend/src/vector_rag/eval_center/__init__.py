"""Vector Evaluation Platform (Ragas) & Full-Link Real-Time Observability (OTel + Arize Phoenix)."""

from .contracts import (
    VectorEvalCapabilitiesResponse,
    VectorEvalCaseInput,
    VectorEvalCompareMetric,
    VectorEvalCompareResponse,
    VectorEvalRunDetail,
    VectorEvalRunRequest,
    VectorEvalRunSummary,
    VectorEvalSampleResult,
    VectorEvalThresholds,
    VectorSpanRecord,
    VectorTelemetrySummaryResponse,
    VectorTraceDetail,
    VectorTraceSummary,
    VectorVersionGateRequest,
)
from .evaluator import VectorEvaluationService
from .telemetry import VectorTelemetryHub, build_rag_spans, compute_grounding_scores

__all__ = [
    "VectorEvalCapabilitiesResponse",
    "VectorEvalCaseInput",
    "VectorEvalCompareMetric",
    "VectorEvalCompareResponse",
    "VectorEvalRunDetail",
    "VectorEvalRunRequest",
    "VectorEvalRunSummary",
    "VectorEvalSampleResult",
    "VectorEvalThresholds",
    "VectorEvaluationService",
    "VectorSpanRecord",
    "VectorTelemetryHub",
    "VectorTelemetrySummaryResponse",
    "VectorTraceDetail",
    "VectorTraceSummary",
    "VectorVersionGateRequest",
    "build_rag_spans",
    "compute_grounding_scores",
]
