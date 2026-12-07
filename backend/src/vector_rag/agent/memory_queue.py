"""通过 PostgreSQL SKIP LOCKED 调度记忆提炼和 Agent 后台任务。"""

from uuid import UUID

from agno.memory import MemoryManager
from sqlalchemy import select

from ..core.errors import VectorError, not_found
from ..models import ProcessingJob
from ..platform import Platform
from ..queue import Lease, cancel_jobs, fenced, finish
from .contracts import VectorAgentChatRequest, VectorAgentTaskDetail, VectorAgentTaskSummary

MEMORY_CAPTURE_INSTRUCTIONS = (
    "Extract durable, user-specific preferences, roles, recurring workflows, owned services, "
    "and long-term domain facts from the conversation turn. "
    "Ignore one-off transient questions, raw SQL rows, or sensitive credentials."
)


async def enqueue_memory_extraction(
    platform: Platform,
    *,
    user_id: str,
    session_id: str,
    user_message: str,
    assistant_answer: str,
) -> UUID:
    """将记忆提炼请求放入 processing_jobs，避免阻塞当前对话。"""
    async with platform.sessions.begin() as session:
        job = ProcessingJob(
            user_id=user_id,
            kind="memory_extract",
            payload={
                "session_id": session_id,
                "user_message": user_message[:4000],
                "assistant_answer": assistant_answer[:4000],
            },
        )
        session.add(job)
        await session.flush()
        return job.id


async def process_memory_job(platform: Platform, lease: Lease) -> None:
    """由 Worker 领取任务并通过 Agno MemoryManager 提炼长期记忆。"""
    payload = lease.payload or {}
    user_message = str(payload.get("user_message") or "").strip()
    assistant_answer = str(payload.get("assistant_answer") or "").strip()

    if not user_message or not platform.agent.llm_enabled:
        async with platform.sessions.begin() as session:
            job = await fenced(session, lease)
            await finish(session, job)
        return

    transcript = f"User: {user_message}\nAssistant: {assistant_answer}"
    try:
        manager = MemoryManager(
            model=platform.agent._build_model(),
            db=platform.agent.db,
            memory_capture_instructions=MEMORY_CAPTURE_INSTRUCTIONS,
            add_memories=True,
            update_memories=True,
            delete_memories=False,
        )
        await manager.acreate_user_memories(
            message=transcript,
            user_id=lease.user_id,
            agent_id="vector-assistant",
        )
    except VectorError:
        raise
    except Exception:
        raise VectorError(
            "memory_extract_failed",
            "Long-term memory distillation failed during background execution",
            503,
        ) from None

    async with platform.sessions.begin() as session:
        job = await fenced(session, lease)
        await finish(session, job)


async def enqueue_agent_task(
    platform: Platform,
    user_id: str,
    request: VectorAgentChatRequest,
) -> VectorAgentTaskSummary:
    """将耗时的对话、规划或目标任务交给 PostgreSQL 队列。"""
    if not platform.agent.llm_enabled:
        raise VectorError("llm_unconfigured", "Vector LLM service is not configured", 503)
    async with platform.sessions.begin() as session:
        job = ProcessingJob(
            user_id=user_id,
            kind="agent_task",
            payload={"request": request.model_dump(mode="json")},
        )
        session.add(job)
        await session.flush()
        await session.refresh(job)
        return VectorAgentTaskSummary(
            task_id=job.id,
            status=job.status,
            mode=request.mode,
            message=request.message[:200],
            attempts=job.attempts,
            error_code=job.error_code,
            created_at=job.created_at,
            finished_at=job.finished_at,
        )


async def process_agent_task_job(platform: Platform, lease: Lease) -> None:
    """由 Worker 执行排队的 Agent 任务并保存完整结果。"""
    raw_req = (lease.payload or {}).get("request")
    if not isinstance(raw_req, dict):
        raise VectorError("invalid_task_payload", "Queued agent task payload is missing", 422)
    req = VectorAgentChatRequest.model_validate(raw_req)
    result = await platform.agent.chat(lease.user_id, req)
    async with platform.sessions.begin() as session:
        job = await fenced(session, lease)
        job.payload = {
            "request": raw_req,
            "result": result.model_dump(mode="json"),
        }
        await finish(session, job)


def _effective_task_status(job: ProcessingJob) -> str:
    result = (job.payload or {}).get("result")
    if (
        job.status == "succeeded"
        and isinstance(result, dict)
        and result.get("status") == "awaiting_approval"
    ):
        return "awaiting_approval"
    return job.status


async def sync_agent_task_result(
    platform: Platform, user_id: str, run_id: str, result_payload: dict
) -> None:
    """继续暂停的运行后，更新关联后台任务的状态和结果。"""
    if not run_id:
        return
    async with platform.sessions.begin() as session:
        jobs = (
            await session.scalars(
                select(ProcessingJob).where(
                    ProcessingJob.user_id == user_id,
                    ProcessingJob.kind == "agent_task",
                    ProcessingJob.payload["result"]["run_id"].astext == run_id,
                )
            )
        ).all()
        for job in jobs:
            payload = job.payload or {}
            job.payload = {**payload, "result": result_payload}


async def list_agent_tasks(
    platform: Platform, user_id: str, *, limit: int = 50
) -> list[VectorAgentTaskSummary]:
    """列出当前账户的 Agent 后台任务。"""
    async with platform.sessions() as session:
        jobs = (
            await session.scalars(
                select(ProcessingJob)
                .where(ProcessingJob.user_id == user_id, ProcessingJob.kind == "agent_task")
                .order_by(ProcessingJob.created_at.desc(), ProcessingJob.id.desc())
                .limit(limit)
            )
        ).all()
    items: list[VectorAgentTaskSummary] = []
    for job in jobs:
        req = (job.payload or {}).get("request") or {}
        items.append(
            VectorAgentTaskSummary(
                task_id=job.id,
                status=_effective_task_status(job),
                mode=req.get("mode", "auto"),
                message=str(req.get("message", ""))[:200],
                attempts=job.attempts,
                error_code=job.error_code,
                created_at=job.created_at,
                finished_at=job.finished_at,
            )
        )
    return items


async def get_agent_task(platform: Platform, user_id: str, task_id: UUID) -> VectorAgentTaskDetail:
    """返回当前账户单个后台任务的状态和已保存结果。"""
    async with platform.sessions() as session:
        job = await session.get(ProcessingJob, (task_id, user_id))
    if job is None or job.kind != "agent_task":
        raise not_found()
    payload = job.payload or {}
    req = payload.get("request") or {}
    return VectorAgentTaskDetail(
        task_id=job.id,
        status=_effective_task_status(job),
        mode=req.get("mode", "auto"),
        message=str(req.get("message", ""))[:200],
        attempts=job.attempts,
        error_code=job.error_code,
        created_at=job.created_at,
        finished_at=job.finished_at,
        result=payload.get("result"),
    )


async def cancel_agent_task(platform: Platform, user_id: str, task_id: UUID) -> dict:
    """取消当前账户待处理、运行中或待审批的后台任务。"""
    async with platform.sessions.begin() as session:
        job = await session.get(ProcessingJob, (task_id, user_id))
        if job is None or job.kind != "agent_task":
            raise not_found()
        effective = _effective_task_status(job)
        if job.status in {"pending", "running"}:
            await cancel_jobs(
                session,
                user_id,
                ProcessingJob.id == task_id,
                ProcessingJob.kind == "agent_task",
            )
            return {"task_id": str(task_id), "status": "cancelled"}
        if effective == "awaiting_approval":
            payload = dict(job.payload or {})
            result = dict(payload.get("result") or {})
            result["status"] = "cancelled"
            result["pending_approvals"] = []
            payload["result"] = result
            job.status = "cancelled"
            job.payload = payload
            return {"task_id": str(task_id), "status": "cancelled"}
        return {"task_id": str(task_id), "status": effective}
