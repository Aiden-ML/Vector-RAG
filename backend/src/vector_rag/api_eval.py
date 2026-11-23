"""Authenticated HTTP and live SSE endpoints for Vector Evaluation & Full-Link Telemetry."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, StreamingResponse

from .api_support import Runtime, User
from .eval_center import (
    VectorEvalCapabilitiesResponse,
    VectorEvalCompareResponse,
    VectorEvalRunDetail,
    VectorEvalRunRequest,
    VectorEvalRunSummary,
    VectorTelemetrySummaryResponse,
    VectorTraceDetail,
    VectorTraceSummary,
    VectorVersionGateRequest,
)
from .eval_center.contracts import PhoenixEvalDataset, PhoenixEvalRunRequest

router = APIRouter(prefix="/v1/eval", tags=["Vector Evaluation & Observability"])


@router.get("/capabilities", response_model=VectorEvalCapabilitiesResponse)
async def eval_capabilities(user: User, runtime: Runtime) -> VectorEvalCapabilitiesResponse:
    """Return active Ragas version, OpenTelemetry/Phoenix status, and evaluation targets."""
    _ = user
    return runtime.eval_center.capabilities()


@router.get("/telemetry/summary", response_model=VectorTelemetrySummaryResponse)
async def telemetry_summary(
    user: User,
    runtime: Runtime,
    window_hours: int = Query(default=24, ge=1, le=720),
) -> VectorTelemetrySummaryResponse:
    """Return real-time full-link operational & semantic KPIs for the authenticated user."""
    return await runtime.telemetry.summary(user, window_hours=window_hours)


@router.get("/telemetry/traces", response_model=list[VectorTraceSummary])
async def telemetry_list_traces(
    user: User,
    runtime: Runtime,
    kind: Literal[
        "rag_search",
        "rag_answer",
        "rag_stream",
        "agent_chat",
        "agent_stream",
        "eval_run",
        "sql_query",
    ]
    | None = None,
    status: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[VectorTraceSummary]:
    """List persisted full-link execution traces owned by the authenticated user."""
    return await runtime.telemetry.list_traces(user, kind=kind, status=status, limit=limit)


@router.get("/telemetry/traces/{trace_id}", response_model=VectorTraceDetail)
async def telemetry_get_trace(trace_id: UUID, user: User, runtime: Runtime) -> VectorTraceDetail:
    """Inspect complete child span waterfall and scores for one execution trace."""
    return await runtime.telemetry.get_trace(user, trace_id)


@router.get("/telemetry/stream")
async def telemetry_live_stream(
    user: User,
    runtime: Runtime,
    include_recent: int = Query(default=5, ge=0, le=50),
):
    """Real-time SSE stream pushing live Vector traces immediately as requests finish."""
    return StreamingResponse(
        runtime.telemetry.stream_live(user, include_recent=include_recent),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/runs")
async def create_eval_run(
    body: VectorEvalRunRequest | PhoenixEvalRunRequest, user: User, runtime: Runtime
):
    """Run a local evaluation or queue a versioned Phoenix experiment."""
    if isinstance(body, PhoenixEvalRunRequest):
        run = await runtime.eval_center.enqueue_phoenix_evaluation(user, body)
        return JSONResponse(run.model_dump(mode="json"), status_code=202)
    if body.async_run:
        summary = await runtime.eval_center.enqueue_evaluation(user, body)
        return JSONResponse(summary.model_dump(mode="json"), status_code=202)
    detail = await runtime.eval_center.run_evaluation(user, body)
    return detail


@router.get("/phoenix/dataset", response_model=PhoenixEvalDataset)
async def phoenix_eval_dataset(user: User, runtime: Runtime):
    """Show the authenticated evaluation account the dataset eligible for regression."""
    return await runtime.eval_center.phoenix.dataset(user)


@router.get("/runs", response_model=list[VectorEvalRunSummary])
async def list_eval_runs(
    user: User,
    runtime: Runtime,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[VectorEvalRunSummary]:
    """List persisted Vector evaluation runs owned by the authenticated user."""
    return await runtime.eval_center.list_runs(user, limit=limit)


@router.get("/runs/{eval_id}", response_model=VectorEvalRunDetail)
async def get_eval_run(eval_id: UUID, user: User, runtime: Runtime) -> VectorEvalRunDetail:
    """Inspect aggregate metrics, gate decision, and per-sample diagnostics of an eval run."""
    return await runtime.eval_center.get_run(user, eval_id)


@router.get("/compare", response_model=VectorEvalCompareResponse)
async def compare_eval_runs(
    user: User,
    runtime: Runtime,
    run_a: UUID = Query(..., description="Baseline evaluation run ID"),
    run_b: UUID = Query(..., description="Candidate evaluation run ID"),
) -> VectorEvalCompareResponse:
    """Compare two owned evaluation runs (e.g. dense vs hybrid vs rerank) with deltas."""
    return await runtime.eval_center.compare_runs(user, run_a, run_b)


@router.post("/versions/{doc_id}/{version}/gate", response_model=VectorEvalRunDetail)
async def evaluate_version_release_gate(
    doc_id: UUID,
    version: int,
    body: VectorVersionGateRequest,
    user: User,
    runtime: Runtime,
) -> VectorEvalRunDetail:
    """Evaluate a staged 'evaluating' document version and trigger publish/reject transition."""
    return await runtime.eval_center.evaluate_version_gate(user, doc_id, version, body)
