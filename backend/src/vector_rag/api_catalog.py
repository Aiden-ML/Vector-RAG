"""提供按账户隔离的数据源、文档、血缘和处理任务接口。"""

import asyncio
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Query, Response, UploadFile
from pydantic import Field
from sqlalchemy import func, select

from .api_support import Input, Page, Runtime, User, fields
from .catalog import get_document, get_source, get_version, queue_version, tombstone
from .core.errors import VectorError, not_found
from .models import (
    ChildChunk,
    CleanReport,
    Document,
    DocVersion,
    ParentChunk,
    ProcessingJob,
    RawFile,
    Source,
)
from .object_store import logical_path
from .parsing import CODE_LANGUAGES, supported
from .queue import cancel_jobs
from .rag.graph_schema import GraphOntology

router = APIRouter(prefix="/v1/data")
SourceKind = Literal["file", "code", "database"]
VersionStatus = Literal["pending", "processing", "evaluating", "published", "failed", "deleted"]
Paging = Annotated[Page, Depends()]
SOURCE_FIELDS = "id name kind config created_at"
DOCUMENT_FIELDS = "id source_id file_path latest_version active_version deleted_at created_at"
VERSION_FIELDS = (
    "version status raw_sha256 chunk_count skipped_chunks embedding_ms created_at published_at"
)
JOB_FIELDS = "id kind doc_id version connection_id source_id table_name status attempts error_code created_at finished_at"


class SourceConfig(Input):
    description: str | None = Field(default=None, max_length=1000)
    domain: str | None = Field(default=None, max_length=100)
    chunk_size: int | None = Field(default=None, ge=256, le=4096)
    chunk_overlap: int | None = Field(default=None, ge=0, le=512)
    min_chunk_size: int | None = Field(default=None, ge=64, le=2048)
    graph_ontology: GraphOntology | None = None


class SourceInput(Input):
    name: str = Field(min_length=1, max_length=200)
    kind: SourceKind
    config: SourceConfig | None = None


class SourceUpdate(Input):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    config: SourceConfig | None = None


def _queued(document: Document, version: DocVersion, job: ProcessingJob | None) -> dict:
    return {
        "doc_id": document.id,
        "version": version.version,
        "status": version.status,
        "job_id": job.id if job else None,
        "deduplicated": job is None,
    }


@router.post("/sources", status_code=201)
async def create_source(body: SourceInput, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        config_data = body.config.model_dump(exclude_none=True) if body.config is not None else {}
        source = Source(user_id=user, name=body.name, kind=body.kind, config=config_data)
        session.add(source)
        await session.flush()
        return fields(source, SOURCE_FIELDS)


@router.get("/sources")
async def list_sources(user: User, runtime: Runtime, page: Paging):
    statement = select(Source).where(Source.user_id == user, Source.is_deleted.is_(False))
    async with runtime.sessions() as session:
        sources = await session.scalars(
            page.select(statement.order_by(Source.created_at.desc(), Source.id))
        )
        return await page.response(
            session, statement, [fields(source, SOURCE_FIELDS) for source in sources]
        )


@router.get("/sources/{source_id}")
async def read_source(source_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        return fields(await get_source(session, user, source_id), SOURCE_FIELDS)


@router.patch("/sources/{source_id}")
async def rename_source(source_id: UUID, body: SourceUpdate, user: User, runtime: Runtime):
    if body.name is None and body.config is None:
        raise VectorError("invalid_request", "Provide name or config to update", 422)
    async with runtime.sessions.begin() as session:
        source = await get_source(session, user, source_id, write=True)
        if body.name is not None:
            source.name = body.name
        if body.config is not None:
            merged: dict[str, Any] = dict(source.config or {})
            merged.update(body.config.model_dump(exclude_none=True))
            if (
                "graph_ontology" in body.config.model_fields_set
                and body.config.graph_ontology is None
            ):
                merged.pop("graph_ontology", None)
            source.config = merged
        return fields(source, SOURCE_FIELDS)


@router.delete("/sources/{source_id}", status_code=202)
async def delete_source(source_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        source = await get_source(session, user, source_id, write=True)
        source.is_deleted = True
        await cancel_jobs(
            session, user, ProcessingJob.source_id == source_id, ProcessingJob.kind == "sync"
        )
        documents = await session.scalars(
            select(Document.id)
            .where(
                Document.user_id == user,
                Document.source_id == source_id,
                Document.deleted_at.is_(None),
            )
            .order_by(Document.id)
        )
        jobs = []
        for document in documents:
            job = await tombstone(session, user, document)
            if job:
                jobs.append(job.id)
        return {"source_id": source_id, "cleanup_job_ids": jobs}


@router.post("/sources/{source_id}/documents", status_code=202)
async def upload_document(
    source_id: UUID,
    user: User,
    runtime: Runtime,
    file: UploadFile,
    path: Annotated[str | None, Form()] = None,
    deduplicate: Annotated[bool | None, Form()] = None,
):
    relative_path = logical_path(path if path is not None else (file.filename or ""))
    async with runtime.sessions() as session:
        source = await get_source(session, user, source_id)
    if source.kind == "database" or not supported(relative_path, source.kind):
        raise VectorError("unsupported_file", "This source does not accept the file type", 415)
    maximum = runtime.settings.max_upload_bytes
    content = await file.read(maximum + 1)
    if len(content) > maximum:
        raise VectorError("upload_limit", "Upload exceeds the configured size limit", 413)
    digest = await asyncio.to_thread(runtime.objects.put, user, content)
    async with runtime.sessions.begin() as session:
        source = await get_source(session, user, source_id, write=True)
        return _queued(
            *(
                await queue_version(
                    session,
                    source,
                    relative_path,
                    digest,
                    len(content),
                    deduplicate=runtime.settings.exact_deduplication
                    if deduplicate is None
                    else deduplicate,
                    allow_revive=True,
                )
            )
        )


@router.get("/documents")
async def list_documents(
    user: User,
    runtime: Runtime,
    page: Paging,
    source_id: UUID | None = None,
    source_type: SourceKind | None = None,
    status: VersionStatus | None = None,
    keyword: Annotated[str | None, Query(max_length=200)] = None,
):
    statement = (
        select(
            Document,
            DocVersion.status,
            Source.kind,
            DocVersion.chunk_count,
            DocVersion.published_at,
        )
        .join(
            DocVersion,
            (Document.id == DocVersion.doc_id)
            & (Document.user_id == DocVersion.user_id)
            & (Document.latest_version == DocVersion.version),
        )
        .join(Source, (Document.source_id == Source.id) & (Document.user_id == Source.user_id))
        .where(Document.user_id == user)
    )
    if source_id:
        statement = statement.where(Document.source_id == source_id)
    extension = func.lower(func.substring(Document.file_path, r"\.[^./]+$"))
    code_type = (Source.kind == "code") | ((Source.kind == "file") & extension.in_(CODE_LANGUAGES))
    if source_type == "code":
        statement = statement.where(code_type)
    elif source_type == "file":
        statement = statement.where(Source.kind == "file", ~code_type)
    elif source_type:
        statement = statement.where(Source.kind == source_type)
    if status:
        statement = statement.where(DocVersion.status == status)
    if keyword:
        statement = statement.where(
            func.lower(Document.file_path).contains(keyword.lower(), autoescape=True)
        )
    async with runtime.sessions() as session:
        rows = await session.execute(
            page.select(statement.order_by(Document.created_at.desc(), Document.id))
        )
        items = [
            {
                "status": state,
                "chunk_count": chunks,
                "published_at": published_at,
                "source_type": _source_type(kind, document.file_path),
                **fields(document, DOCUMENT_FIELDS),
            }
            for document, state, kind, chunks, published_at in rows
        ]
        return await page.response(session, statement, items)


def _source_type(kind: str, path: str) -> str:
    extension = "." + path.rsplit(".", 1)[-1].lower()
    return "code" if kind == "file" and extension in CODE_LANGUAGES else kind


@router.get("/documents/{doc_id}")
async def read_document(doc_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        document = await get_document(session, user, doc_id)
        latest = await get_version(session, user, doc_id, document.latest_version)
        return {"status": latest.status, **fields(document, DOCUMENT_FIELDS)}


@router.get("/documents/{doc_id}/versions")
async def list_versions(doc_id: UUID, user: User, runtime: Runtime, page: Paging):
    statement = select(DocVersion).where(DocVersion.user_id == user, DocVersion.doc_id == doc_id)
    async with runtime.sessions() as session:
        await get_document(session, user, doc_id)
        versions = await session.scalars(page.select(statement.order_by(DocVersion.version.desc())))
        return await page.response(
            session, statement, [fields(version, VERSION_FIELDS) for version in versions]
        )


@router.get("/documents/{doc_id}/versions/{version}/original")
async def read_original(doc_id: UUID, version: int, user: User, runtime: Runtime):
    """仅读取当前账户已发布且未删除的引用版本，原件缺失时返回 404。"""
    async with runtime.sessions() as session:
        document = await get_document(session, user, doc_id)
        entry = await get_version(session, user, doc_id, version)
        if document.deleted_at or entry.status != "published":
            raise not_found()
        digest = entry.raw_sha256
    try:
        content = await asyncio.to_thread(runtime.objects.read, user, digest)
    except FileNotFoundError as exc:
        raise not_found() from exc
    return Response(
        content,
        media_type="application/octet-stream",
        headers={"Cache-Control": "private, no-store", "Content-Disposition": "attachment"},
    )


@router.get("/documents/{doc_id}/versions/{version}/cleaning-report")
async def read_report(doc_id: UUID, version: int, user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        report = await session.get(CleanReport, (user, doc_id, version))
        if report is None:
            raise not_found()
        return report.report


@router.get("/documents/{doc_id}/versions/{version}/lineage")
async def read_lineage(doc_id: UUID, version: int, user: User, runtime: Runtime, page: Paging):
    async with runtime.sessions() as session:
        document = await get_document(session, user, doc_id)
        entry = await get_version(session, user, doc_id, version)
        source = await session.get(Source, (document.source_id, user))
        raw = await session.get(RawFile, (entry.raw_sha256, user))
        report = await session.get(CleanReport, (user, doc_id, version))
        rows = await session.execute(
            select(ChildChunk, ParentChunk)
            .join(
                ParentChunk,
                (ChildChunk.user_id == ParentChunk.user_id)
                & (ChildChunk.doc_id == ParentChunk.doc_id)
                & (ChildChunk.version == ParentChunk.version)
                & (ChildChunk.parent_id == ParentChunk.id),
            )
            .where(
                ChildChunk.user_id == user,
                ChildChunk.doc_id == doc_id,
                ChildChunk.version == version,
            )
            .order_by(ChildChunk.position)
            .offset(page.offset)
            .limit(page.limit)
        )
        return {
            "source": fields(source, SOURCE_FIELDS),
            "raw_file": fields(raw, "sha256 size_bytes"),
            "version": fields(entry, VERSION_FIELDS),
            "provenance": entry.provenance,
            "cleaning_report": report.report if report else None,
            "qdrant_collection": runtime.vectors.collection,
            "chunks": [
                {
                    **fields(child, "id parent_id position content_hash locator"),
                    "parent_locator": parent.locator,
                }
                for child, parent in rows
            ],
        }


@router.get("/documents/{doc_id}/versions/{version}/parents/{parent_id}")
async def read_parent(doc_id: UUID, version: int, parent_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        parent = await session.get(
            ParentChunk,
            {
                "user_id": user,
                "doc_id": doc_id,
                "version": version,
                "id": parent_id,
            },
        )
        document = await get_document(session, user, doc_id)
        if parent is None or document.deleted_at:
            raise not_found()
        return fields(parent, "id doc_id version content locator")


@router.post("/documents/{doc_id}/rebuild", status_code=202)
async def rebuild(doc_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        document = await get_document(session, user, doc_id)
        source = await get_source(session, user, document.source_id, write=True)
        await session.refresh(document)
        version = await get_version(session, user, doc_id, document.latest_version)
        raw = await session.get(RawFile, (version.raw_sha256, user))
        inherited_provenance = {
            key: value
            for key, value in (version.provenance or {}).items()
            if key not in {"evaluation", "quarantined_private_key"}
        }
        return _queued(
            *(
                await queue_version(
                    session,
                    source,
                    document.file_path,
                    raw.sha256,
                    raw.size_bytes,
                    deduplicate=False,
                    provenance=inherited_provenance,
                )
            )
        )


@router.delete("/documents/{doc_id}", status_code=202)
async def delete_document(doc_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        job = await tombstone(session, user, doc_id)
        return {"doc_id": doc_id, "status": "deleted", "job_id": job.id if job else None}


@router.get("/jobs/{job_id}")
async def read_job(job_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        job = await session.get(ProcessingJob, (job_id, user))
        if job is None:
            raise not_found()
        return fields(job, JOB_FIELDS)


@router.post("/jobs/{job_id}/retry", status_code=202)
async def retry_job(job_id: UUID, user: User, runtime: Runtime):
    from .core.db import lock

    async with runtime.sessions.begin() as session:
        job = await session.get(ProcessingJob, (job_id, user))
        if job is None:
            raise not_found()
        if job.doc_id:
            await lock(session, "document", user, job.doc_id)
        if job.kind == "sync":
            from .db_sync import owned_connection

            await lock(session, "connection", user, job.connection_id)
            await owned_connection(session, user, job.connection_id, write=True)
            await get_source(session, user, job.source_id, write=True)
        await session.refresh(job, with_for_update=True)
        if job.status != "failed":
            raise VectorError("job_not_failed", "Only failed jobs can be retried", 409)
        if job.doc_id and job.kind != "delete":
            document = await get_document(session, user, job.doc_id)
            if document.deleted_at:
                raise VectorError("document_deleted", "The document has been deleted", 409)
        if job.version is not None and job.kind in {"index", "project"}:
            entry = await get_version(session, user, job.doc_id, job.version)
            if entry.provenance.get("quarantined_private_key"):
                raise VectorError(
                    "version_quarantined", "Rebuild the original to produce a clean version", 409
                )
            report = await session.get(CleanReport, (user, job.doc_id, job.version))
            if report and report.report.get("gate") == "rejected":
                raise VectorError("quality_rejected", "The original failed the quality gate", 409)
            if entry.status != "published":
                entry.status = "pending" if job.kind == "index" else "processing"
        if (
            job.kind == "eval_run"
            and isinstance(job.payload, dict)
            and job.payload.get("eval_run_id")
        ):
            from .models import VectorEvalRun

            eval_row = await session.get(
                VectorEvalRun, (UUID(str(job.payload["eval_run_id"])), user)
            )
            if eval_row is not None:
                eval_row.status = "pending"
                eval_row.error_code = None
                eval_row.finished_at = None
        job.status = "pending"
        job.attempts = 0
        job.finished_at = None
        job.error_code = None
        job.available_at = await session.scalar(select(func.clock_timestamp()))
        return fields(job, JOB_FIELDS)
