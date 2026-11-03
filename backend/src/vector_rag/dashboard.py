"""Aggregate user-owned data assets, pipeline health and SQL activity."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from sqlalchemy import func, select, text

from .api_catalog import JOB_FIELDS, Paging
from .api_support import Runtime, User, fields
from .models import CleanReport, DBConnection, Document, DocVersion, ProcessingJob, Source, SQLAudit

router = APIRouter(prefix="/v1/data/dashboard")


async def _count(session, model, *conditions) -> int:
    return await session.scalar(select(func.count()).select_from(model).where(*conditions))


@router.get("/overview")
async def overview(user: User, runtime: Runtime):
    """Return tenant-only totals, including active chunks and the last 24 hours of SQL."""
    async with runtime.sessions.begin() as session:
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        source_count = await _count(
            session, Source, Source.user_id == user, Source.is_deleted.is_(False)
        )
        document_count = await _count(
            session, Document, Document.user_id == user, Document.deleted_at.is_(None)
        )
        versions = dict(
            (
                await session.execute(
                    select(DocVersion.status, func.count())
                    .where(
                        DocVersion.user_id == user,
                    )
                    .group_by(DocVersion.status)
                )
            ).all()
        )
        jobs = dict(
            (
                await session.execute(
                    select(ProcessingJob.status, func.count())
                    .where(
                        ProcessingJob.user_id == user,
                    )
                    .group_by(ProcessingJob.status)
                )
            ).all()
        )
        connections = dict(
            (
                await session.execute(
                    select(DBConnection.health, func.count())
                    .where(
                        DBConnection.user_id == user,
                        DBConnection.is_deleted.is_(False),
                    )
                    .group_by(DBConnection.health)
                )
            ).all()
        )
        indexed = await session.scalar(
            select(func.coalesce(func.sum(DocVersion.chunk_count), 0))
            .join(
                Document,
                (Document.user_id == DocVersion.user_id)
                & (Document.id == DocVersion.doc_id)
                & (Document.active_version == DocVersion.version),
            )
            .where(
                Document.user_id == user,
                Document.deleted_at.is_(None),
                DocVersion.status == "published",
            )
        )
        total_chunks, skipped, embedding_ms = (
            await session.execute(
                select(
                    func.coalesce(func.sum(DocVersion.chunk_count), 0),
                    func.coalesce(func.sum(DocVersion.skipped_chunks), 0),
                    func.coalesce(func.sum(DocVersion.embedding_ms), 0),
                ).where(DocVersion.user_id == user, DocVersion.published_at.is_not(None))
            )
        ).one()
        hits = dict(
            (
                await session.execute(
                    text("""
            SELECT hit.key, sum(cast(hit.value AS integer))
            FROM clean_reports
            CROSS JOIN LATERAL jsonb_each_text(report -> 'redactions') AS hit
            WHERE user_id = :owner
            GROUP BY hit.key
        """),
                    {"owner": user},
                )
            ).all()
        )
        rejected = await _count(
            session,
            CleanReport,
            CleanReport.user_id == user,
            CleanReport.report["gate"].astext == "rejected",
        )
        queries, latency, blocked = (
            await session.execute(
                select(
                    func.count(),
                    func.coalesce(func.avg(SQLAudit.duration_ms), 0),
                    func.count().filter(SQLAudit.status == "blocked"),
                ).where(
                    SQLAudit.user_id == user,
                    SQLAudit.created_at >= func.now() - text("interval '24 hours'"),
                )
            )
        ).one()
    terminal = jobs.get("succeeded", 0) + jobs.get("failed", 0)
    return {
        "assets": {
            "sources": source_count,
            "connections": sum(connections.values()),
            "documents": document_count,
            "versions": sum(versions.values()),
            "indexed_chunks": indexed,
        },
        "pipeline": {
            "versions": versions,
            "jobs": jobs,
            "backlog": jobs.get("pending", 0),
            "failure_rate": jobs.get("failed", 0) / terminal if terminal else 0,
        },
        "quality": {"redactions": hits, "gate_rejections": rejected},
        "incremental": {
            "total_chunks": total_chunks,
            "skipped_chunks": skipped,
            "saved_embedding_ratio": skipped / total_chunks if total_chunks else 0,
            "embedding_ms": embedding_ms,
        },
        "database": {
            "connections": connections,
            "queries_24h": queries,
            "average_query_ms_24h": float(latency),
            "blocked_queries_24h": blocked,
        },
    }


@router.get("/jobs")
async def overview_jobs(
    user: User,
    runtime: Runtime,
    page: Paging,
    status: Literal["pending", "running", "succeeded", "failed", "cancelled"] | None = None,
    kind: Annotated[
        Literal["index", "project", "delete", "sync", "memory_extract", "agent_task", "eval_run"]
        | None,
        Query(),
    ] = None,
):
    """Filter the owner-scoped queue and return a page with its total count."""
    conditions = [ProcessingJob.user_id == user]
    if status:
        conditions.append(ProcessingJob.status == status)
    if kind:
        conditions.append(ProcessingJob.kind == kind)
    async with runtime.sessions() as session:
        total = await _count(session, ProcessingJob, *conditions)
        rows = await session.scalars(
            select(ProcessingJob)
            .where(*conditions)
            .order_by(ProcessingJob.created_at.desc(), ProcessingJob.id)
            .offset(page.offset)
            .limit(page.limit)
        )
        return {"total": total, "items": [fields(row, JOB_FIELDS) for row in rows]}
