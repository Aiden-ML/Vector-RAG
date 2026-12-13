"""提供评测和运行追踪所需的鉴权 HTTP 与 SSE 接口。"""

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
    """返回评测引擎版本、轨迹导出状态和可用的评测目标。"""
    _ = user
    return runtime.eval_center.capabilities()


@router.get("/telemetry/summary", response_model=VectorTelemetrySummaryResponse)
async def telemetry_summary(
    user: User,
    runtime: Runtime,
    window_hours: int = Query(default=24, ge=1, le=720),
) -> VectorTelemetrySummaryResponse:
    """返回当前账户的实时运行指标和回答质量指标。"""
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
    """列出当前账户已保存的运行轨迹。"""
    return await runtime.telemetry.list_traces(user, kind=kind, status=status, limit=limit)


@router.get("/telemetry/traces/{trace_id}", response_model=VectorTraceDetail)
async def telemetry_get_trace(trace_id: UUID, user: User, runtime: Runtime) -> VectorTraceDetail:
    """返回一条轨迹的完整步骤和各项评分。"""
    return await runtime.telemetry.get_trace(user, trace_id)


@router.get("/telemetry/stream")
async def telemetry_live_stream(
    user: User,
    runtime: Runtime,
    include_recent: int = Query(default=5, ge=0, le=50),
):
    """运行完成后，通过 SSE 向当前账户推送轨迹。"""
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
    """运行本地评测，或为指定版本的数据集提交后台实验。"""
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
    """返回当前获授权评测账户可运行回归的配置数据集。"""
    return await runtime.eval_center.phoenix.dataset(user)


@router.get("/runs", response_model=list[VectorEvalRunSummary])
async def list_eval_runs(
    user: User,
    runtime: Runtime,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[VectorEvalRunSummary]:
    """列出当前账户已保存的评测记录。"""
    return await runtime.eval_center.list_runs(user, limit=limit)


@router.get("/runs/{eval_id}", response_model=VectorEvalRunDetail)
async def get_eval_run(eval_id: UUID, user: User, runtime: Runtime) -> VectorEvalRunDetail:
    """返回一轮评测的汇总指标、发布决定和逐样本结果。"""
    return await runtime.eval_center.get_run(user, eval_id)


@router.get("/compare", response_model=VectorEvalCompareResponse)
async def compare_eval_runs(
    user: User,
    runtime: Runtime,
    run_a: UUID = Query(..., description="Baseline evaluation run ID"),
    run_b: UUID = Query(..., description="Candidate evaluation run ID"),
) -> VectorEvalCompareResponse:
    """比较当前账户的两轮评测，返回各项差值。"""
    return await runtime.eval_center.compare_runs(user, run_a, run_b)


@router.post("/versions/{doc_id}/{version}/gate", response_model=VectorEvalRunDetail)
async def evaluate_version_release_gate(
    doc_id: UUID,
    version: int,
    body: VectorVersionGateRequest,
    user: User,
    runtime: Runtime,
) -> VectorEvalRunDetail:
    """评测处于 evaluating 状态的文档版本，随后发布或拒绝该版本。"""
    return await runtime.eval_center.evaluate_version_gate(user, doc_id, version, body)
