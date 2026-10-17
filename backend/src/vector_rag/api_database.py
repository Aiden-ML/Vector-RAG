"""Manage encrypted data connections, schema discovery, table sync and SQL audits."""

import asyncio
from time import perf_counter
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import func, select

from .api_catalog import Paging
from .api_support import Input, Runtime, User, fields
from .catalog import get_source
from .core.db import lock
from .core.errors import VectorError
from .db_sync import configured_table, owned_connection
from .external_db import ConnectionInput, TableAccess, inspect_schema, parse_dsn, validate_tables
from .models import DBConnection, ProcessingJob, SQLAudit
from .queue import cancel_jobs
from .sql_gateway import blocked_sql, check_select, run_read_query

router = APIRouter(prefix="/v1/data/db-connections")
PUBLIC = "id name dialect tables health checked_at created_at revision"


class SQLRequest(Input):
    sql: str = Field(min_length=1, max_length=20_000)


class SyncRequest(Input):
    source_id: UUID
    schema_name: str
    table_name: str
    reconcile_deleted: bool = False


def _set_connection(runtime: Runtime, connection: DBConnection, body: ConnectionInput) -> None:
    url, dialect = parse_dsn(body.dsn)
    validate_tables(url, dialect, body.tables)
    previous = {
        (item["schema_name"], item["table_name"]): item.get("index_mode", "rows")
        for item in connection.tables or []
    }
    connection.name = body.name
    connection.dialect = dialect
    connection.encrypted_dsn = runtime.cipher.encrypt(body.dsn)
    connection.tables = [
        {
            **table.model_dump(),
            "index_mode": (
                table.index_mode
                if "index_mode" in table.model_fields_set
                else previous.get((table.schema_name, table.table_name), table.index_mode)
            ),
        }
        for table in body.tables
    ]
    connection.schema_cache = None
    connection.checked_at = None
    connection.health = "unchecked"


@router.post("", status_code=201)
async def create_connection(body: ConnectionInput, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        item = DBConnection(user_id=user)
        _set_connection(runtime, item, body)
        session.add(item)
        await session.flush()
        return fields(item, PUBLIC)


@router.get("")
async def list_connections(user: User, runtime: Runtime, page: Paging):
    statement = select(DBConnection).where(
        DBConnection.user_id == user, DBConnection.is_deleted.is_(False)
    )
    async with runtime.sessions() as session:
        items = await session.scalars(
            page.select(statement.order_by(DBConnection.created_at.desc(), DBConnection.id))
        )
        return await page.response(session, statement, [fields(item, PUBLIC) for item in items])


@router.get("/{conn_id}")
async def read_connection(conn_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        return fields(await owned_connection(session, user, conn_id), PUBLIC)


@router.put("/{conn_id}")
async def replace_connection(conn_id: UUID, body: ConnectionInput, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        await lock(session, "connection", user, conn_id)
        item = await owned_connection(session, user, conn_id, write=True)
        _set_connection(runtime, item, body)
        item.revision += 1
        await cancel_jobs(
            session, user, ProcessingJob.connection_id == conn_id, ProcessingJob.kind == "sync"
        )
        return fields(item, PUBLIC)


@router.delete("/{conn_id}")
async def delete_connection(conn_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        await lock(session, "connection", user, conn_id)
        item = await owned_connection(session, user, conn_id, write=True)
        item.is_deleted = True
        item.encrypted_dsn = b""
        item.schema_cache = None
        item.revision += 1
        await cancel_jobs(
            session, user, ProcessingJob.connection_id == conn_id, ProcessingJob.kind == "sync"
        )
        return {"id": conn_id, "status": "deleted"}


async def _schema(conn_id: UUID, user: User, runtime: Runtime, refresh: bool):
    async with runtime.sessions() as session:
        snapshot = await owned_connection(session, user, conn_id)
        if snapshot.schema_cache is not None and not refresh:
            return {
                "tables": snapshot.schema_cache,
                "checked_at": snapshot.checked_at,
                "health": snapshot.health,
            }

    problem = None
    tables = None
    try:
        tables = await asyncio.to_thread(
            inspect_schema,
            runtime.settings,
            runtime.cipher.decrypt(snapshot.encrypted_dsn),
            [TableAccess.model_validate(table) for table in snapshot.tables],
        )
    except Exception as error:
        problem = (
            error
            if isinstance(error, VectorError)
            else VectorError(
                "database_unavailable", "External database schema could not be read", 503
            )
        )
    async with runtime.sessions.begin() as session:
        item = await owned_connection(session, user, conn_id, write=True)
        if item.revision != snapshot.revision:
            raise VectorError(
                "connection_changed", "The connection changed during schema discovery", 409
            )
        if problem is None:
            item.schema_cache = tables
        item.health = "offline" if problem else "online"
        item.checked_at = await session.scalar(select(func.clock_timestamp()))
        result = {"tables": item.schema_cache, "checked_at": item.checked_at, "health": item.health}
    if problem:
        raise problem from None
    return result


@router.get("/{conn_id}/schema")
async def schema(conn_id: UUID, user: User, runtime: Runtime, refresh: bool = False):
    return await _schema(conn_id, user, runtime, refresh)


@router.post("/{conn_id}/probe")
async def probe(conn_id: UUID, user: User, runtime: Runtime):
    result = await _schema(conn_id, user, runtime, True)
    return {key: result[key] for key in ("health", "checked_at")}


@router.post("/{conn_id}/sync", status_code=202)
async def schedule_sync(conn_id: UUID, body: SyncRequest, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        await lock(session, "connection", user, conn_id)
        item = await owned_connection(session, user, conn_id, write=True)
        source = await get_source(session, user, body.source_id, write=True)
        if source.kind != "database":
            raise VectorError("invalid_source", "Sync requires a database source", 422)
        key = f"{body.schema_name}.{body.table_name}"
        configured_table(item, key)
        job = await session.scalar(
            select(ProcessingJob)
            .where(
                ProcessingJob.user_id == user,
                ProcessingJob.connection_id == conn_id,
                ProcessingJob.source_id == source.id,
                ProcessingJob.table_name == key,
                ProcessingJob.kind == "sync",
                ProcessingJob.status.in_(["pending", "running"]),
            )
            .order_by(ProcessingJob.created_at.desc(), ProcessingJob.id)
            .limit(1)
        )
        if job is None:
            job = ProcessingJob(
                user_id=user,
                connection_id=conn_id,
                source_id=source.id,
                table_name=key,
                kind="sync",
                reconcile_deleted=body.reconcile_deleted,
            )
            session.add(job)
            await session.flush()
        elif body.reconcile_deleted and not job.reconcile_deleted:
            raise VectorError(
                "sync_already_scheduled",
                "A sync without deletion reconciliation is in progress",
                409,
            )
        return {"job_id": job.id, "status": job.status}


@router.post("/{conn_id}/query")
async def query(conn_id: UUID, body: SQLRequest, user: User, runtime: Runtime):
    started = perf_counter()
    issue = None
    row_count = 0
    async with runtime.sessions() as session:
        snapshot = await owned_connection(session, user, conn_id)

    audit = blocked_sql(body.sql)
    try:
        allowlist = [TableAccess.model_validate(table) for table in snapshot.tables]
        checked = check_select(body.sql, snapshot.dialect, allowlist)
        audit = checked.audit_sql
        dsn = runtime.cipher.decrypt(snapshot.encrypted_dsn)
        result = await asyncio.to_thread(run_read_query, runtime.settings, dsn, checked)
        row_count = len(result["rows"])
        status = "succeeded"
    except VectorError as error:
        status = "blocked" if error.code == "sql_blocked" else "failed"
        issue = error
    except Exception:
        status = "failed"
        issue = VectorError("query_failed", "External database could not complete the query", 502)

    async with runtime.sessions.begin() as session:
        # Revalidate the revision before releasing rows fetched with the old allowlist.
        try:
            item = await owned_connection(session, user, conn_id, share=True)
            if item.revision != snapshot.revision:
                raise VectorError(
                    "connection_changed", "The connection changed during the query", 409
                )
        except VectorError as error:
            status = "failed"
            row_count = 0
            issue = error
        duration = int((perf_counter() - started) * 1000)
        session.add(
            SQLAudit(
                user_id=user,
                connection_id=conn_id,
                sql=audit,
                status=status,
                duration_ms=duration,
                row_count=row_count,
            )
        )
    if issue:
        raise issue from None
    return {**result, "row_count": row_count, "duration_ms": duration}
