"""在 PostgreSQL 中领取、重试任务并验证租约令牌。"""

from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .models import DocVersion, ProcessingJob, VectorEvalRun


class LeaseLost(Exception):
    """当前 Worker 已失去这条任务的租约。"""


@dataclass(frozen=True)
class Lease:
    job_id: UUID
    user_id: str
    token: int
    kind: str
    doc_id: UUID | None
    version: int | None
    connection_id: UUID | None
    source_id: UUID | None
    table_name: str | None
    reconcile_deleted: bool
    payload: dict = field(default_factory=dict)


async def cancel_jobs(
    session: AsyncSession,
    user_id: str,
    scope: ColumnElement[bool],
    *conditions: ColumnElement[bool],
) -> None:
    """在调用方事务内取消待处理任务，使运行中的租约失效。"""
    await session.execute(
        update(ProcessingJob)
        .where(
            ProcessingJob.user_id == user_id,
            ProcessingJob.status.in_(["pending", "running"]),
            scope,
            *conditions,
        )
        .values(status="cancelled", lease_expires_at=None, finished_at=func.clock_timestamp())
    )


async def claim(session: AsyncSession, seconds: int, max_attempts: int) -> Lease | None:
    """领取一条可运行或租约已过期的任务，并增加其租约令牌。"""
    clock = func.clock_timestamp()
    job = await session.scalar(
        select(ProcessingJob)
        .where(
            or_(
                and_(ProcessingJob.status == "pending", ProcessingJob.available_at <= clock),
                and_(ProcessingJob.status == "running", ProcessingJob.lease_expires_at <= clock),
            )
        )
        .order_by(ProcessingJob.available_at, ProcessingJob.created_at, ProcessingJob.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job is None:
        return None
    now = await session.scalar(select(clock))
    if job.attempts >= max_attempts:
        await complete_failure(session, job, "lease_exhausted", now)
        return None
    job.status = "running"
    job.attempts += 1
    job.fencing_token += 1
    job.error_code = None
    job.lease_expires_at = now + timedelta(seconds=seconds)
    return Lease(
        job.id,
        job.user_id,
        job.fencing_token,
        job.kind,
        job.doc_id,
        job.version,
        job.connection_id,
        job.source_id,
        job.table_name,
        job.reconcile_deleted,
        dict(job.payload or {}),
    )


async def fenced(session: AsyncSession, lease: Lease, *, renew_seconds: int = 0) -> ProcessingJob:
    """锁定任务记录，按 PostgreSQL 时钟核验令牌和过期时间。"""
    job = await session.get(
        ProcessingJob, (lease.job_id, lease.user_id), with_for_update=True, populate_existing=True
    )
    now = await session.scalar(select(func.clock_timestamp()))
    if (
        job is None
        or job.status != "running"
        or job.fencing_token != lease.token
        or not job.lease_expires_at
        or job.lease_expires_at <= now
    ):
        raise LeaseLost
    if renew_seconds:
        job.lease_expires_at = now + timedelta(seconds=renew_seconds)
        await session.flush()
    return job


async def complete_failure(
    session: AsyncSession, job: ProcessingJob, code: str, now, *, clean_partial_index: bool = True
) -> None:
    """结束重试并保存失败原因，保留先前提交的删除状态。"""
    job.status = "failed"
    job.error_code = code
    job.finished_at = now
    job.lease_expires_at = None
    if job.kind in {"index", "project"} and job.version is not None:
        version = await session.get(DocVersion, (job.user_id, job.doc_id, job.version))
        if version and version.status in {"pending", "processing", "evaluating"}:
            version.status = "failed"
            if job.kind == "index" and clean_partial_index:
                # Qdrant 可能已经写入前面的批次，清理任务独立重试。
                session.add(
                    ProcessingJob(
                        user_id=job.user_id, doc_id=job.doc_id, version=job.version, kind="delete"
                    )
                )
    elif job.kind == "eval_run":
        raw_eval_id = (job.payload or {}).get("eval_run_id")
        if raw_eval_id:
            try:
                eval_uuid = UUID(str(raw_eval_id))
            except ValueError:
                eval_uuid = None
            if eval_uuid is not None:
                eval_run = await session.get(VectorEvalRun, (eval_uuid, job.user_id))
                if eval_run and eval_run.status in {"pending", "running"}:
                    eval_run.status = "failed"
                    eval_run.error_code = code
                    eval_run.finished_at = now


async def finish(session: AsyncSession, job: ProcessingJob) -> None:
    """在调用方事务内提交当前租约的完成状态。"""
    job.status = "succeeded"
    job.finished_at = await session.scalar(select(func.clock_timestamp()))
    job.lease_expires_at = None
