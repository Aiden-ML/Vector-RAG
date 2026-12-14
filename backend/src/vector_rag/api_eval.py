"""提供评测和运行追踪所需的鉴权 HTTP 与 SSE 接口。"""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select

from .api_support import Runtime, User
from .core.errors import VectorError, not_found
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
from .eval_center.contracts import (
    PhoenixEvalDataset,
    PhoenixEvalRunRequest,
    VectorEvalDatasetDetail,
    VectorEvalDatasetInput,
    VectorEvalDatasetRunInput,
)
from .models import VectorEvalDataset

router = APIRouter(prefix="/v1/eval", tags=["Vector Evaluation & Observability"])


@router.post("/datasets", response_model=VectorEvalDatasetDetail, status_code=201)
async def create_eval_dataset(body: VectorEvalDatasetInput, user: User, runtime: Runtime):
    """保存当前账户的评测样本快照，供后续实验重复运行。"""
    async with runtime.sessions.begin() as session:
        row = VectorEvalDataset(**body.model_dump(mode="json"), user_id=user)
        session.add(row)
        await session.flush()
        return VectorEvalDatasetDetail(id=row.id, **body.model_dump())


@router.get("/datasets", response_model=list[VectorEvalDatasetDetail])
async def list_eval_datasets(user: User, runtime: Runtime, limit: int = Query(25, ge=1, le=100)):
    """按创建时间返回当前账户保存的评测数据集。"""
    async with runtime.sessions() as session:
        rows = await session.scalars(
            select(VectorEvalDataset)
            .where(VectorEvalDataset.user_id == user)
            .order_by(VectorEvalDataset.created_at.desc(), VectorEvalDataset.id)
            .limit(limit)
        )
        return [VectorEvalDatasetDetail.model_validate(row, from_attributes=True) for row in rows]


@router.post("/datasets/{dataset_id}/runs", response_model=VectorEvalRunSummary, status_code=202)
async def queue_dataset_run(
    dataset_id: UUID, body: VectorEvalDatasetRunInput, user: User, runtime: Runtime
):
    """读取当前账户的冻结样本并将实验交给 Vector Worker。"""
    async with runtime.sessions() as session:
        row = await session.get(VectorEvalDataset, (dataset_id, user))
        if row is None:
            raise not_found()
        if row.target != "rag" and body.use_graph is not None:
            raise VectorError("invalid_eval_target", "Graph comparison requires a RAG dataset", 422)
        cases = row.cases
        if body.use_graph is not None:
            mode = "hybrid_graph" if body.use_graph else "hybrid"
            cases = [{**case, "mode": mode} for case in cases]
        request = VectorEvalRunRequest(
            name=body.name or row.name,
            target=row.target,
            cases=cases,
            use_llm_judge=body.use_llm_judge,
            async_run=True,
        )
    return await runtime.eval_center.enqueue_evaluation(user, request, dataset_id=dataset_id)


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
