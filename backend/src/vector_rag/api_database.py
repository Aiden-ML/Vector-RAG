"""Manage encrypted data connections, schema discovery, table sync and SQL audits."""

import asyncio
from time import perf_counter
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field, SecretStr
from sqlalchemy import func, inspect, select, text

from .api_catalog import Paging
from .api_support import Input, Runtime, User, fields
from .catalog import get_source
from .core.db import lock
from .core.errors import VectorError
from .db_sync import configured_table, owned_connection
from .external_db import (
    SYSTEM_SCHEMAS,
    ConnectionInput,
    TableAccess,
    inspect_schema,
    parse_dsn,
    read_engine,
    validate_tables,
)
from .models import DBConnection, ProcessingJob, SQLAudit
from .queue import cancel_jobs
from .sql_gateway import blocked_sql, check_select, run_read_query

router = APIRouter(prefix="/v1/data/db-connections")
PUBLIC = "id name dialect tables governance health checked_at created_at revision"
MaskRule = Literal["none", "phone", "email", "id_card", "name", "bank_card", "mask_all"]


class SQLRequest(Input):
    sql: str = Field(min_length=1, max_length=20_000)


class SyncRequest(Input):
    source_id: UUID
    schema_name: str
    table_name: str
    reconcile_deleted: bool = False


class ProbePreviewRequest(Input):
    dsn: SecretStr
    tables: list[TableAccess] = Field(default_factory=list, max_length=100)


class ColumnGovernance(Input):
    alias: str | None = Field(default=None, max_length=200)
    comment: str | None = Field(default=None, max_length=500)
    mask: MaskRule = "none"


class TableGovernance(Input):
    alias: str | None = Field(default=None, max_length=200)
    comment: str | None = Field(default=None, max_length=500)
    columns: dict[str, ColumnGovernance] = Field(default_factory=dict)


class GovernanceUpdate(Input):
    tables: dict[str, TableGovernance] = Field(default_factory=dict)


class TablesUpdate(Input):
    tables: list[TableAccess] = Field(min_length=1, max_length=100)


def _apply_mask_value(value: Any, rule: str) -> Any:
    if value is None or rule in ("", "none"):
        return value
    s = str(value)
    if not s:
        return value
    if rule == "mask_all":
        return "******"
    if rule == "phone":
        return f"{s[:3]}****{s[-4:]}" if len(s) >= 7 else "***"
    if rule == "email":
        if "@" in s:
            local, domain = s.split("@", 1)
            prefix = local[:2] if len(local) > 2 else local[:1]
            return f"{prefix}***@{domain}"
        return "***"
    if rule == "id_card":
        return f"{s[:4]}**********{s[-4:]}" if len(s) >= 8 else "****"
    if rule == "bank_card":
        return f"**** **** **** {s[-4:]}" if len(s) >= 4 else "****"
    if rule == "name":
        return f"{s[0]}{'*' * max(1, len(s) - 1)}"
    return value


def _mask_query_result(result: dict[str, Any], governance: dict[str, Any] | None) -> dict[str, Any]:
    if not governance or not isinstance(governance, dict):
        return result
    tables_cfg = governance.get("tables")
    if not isinstance(tables_cfg, dict) or not tables_cfg:
        return result
    col_rules: dict[str, str] = {}
    for table_cfg in tables_cfg.values():
        if not isinstance(table_cfg, dict):
            continue
        cols = table_cfg.get("columns")
        if not isinstance(cols, dict):
            continue
        for col_name, col_cfg in cols.items():
            if isinstance(col_cfg, dict):
                rule = col_cfg.get("mask", "none")
                if rule and rule != "none":
                    col_rules[col_name.lower()] = rule
    if not col_rules:
        return result
    columns: list[str] = result.get("columns") or []
    rule_by_idx = {
        idx: col_rules[col.lower()] for idx, col in enumerate(columns) if col.lower() in col_rules
    }
    if not rule_by_idx:
        return result
    masked_rows = [
        [
            _apply_mask_value(cell, rule_by_idx[idx]) if idx in rule_by_idx else cell
            for idx, cell in enumerate(row)
        ]
        for row in (result.get("rows") or [])
    ]
    return {**result, "rows": masked_rows}


def _probe_preview_sync(settings, dsn: SecretStr, tables: list[TableAccess]) -> dict[str, Any]:
    started = perf_counter()
    url, dialect = parse_dsn(dsn)
    if tables:
        validate_tables(url, dialect, tables)
    engine, dialect = read_engine(settings, dsn)
    discovered: list[dict[str, str]] = []
    try:
        with engine.connect() as connection, connection.begin():
            connection.execute(text("SELECT 1"))
            if dialect == "postgres":
                # PostgreSQL exposes catalog entries even when the connected role cannot read them.
                statement = text("""
                    SELECT schema.nspname AS schema_name, relation.relname AS table_name
                    FROM pg_catalog.pg_class AS relation
                    JOIN pg_catalog.pg_namespace AS schema ON schema.oid = relation.relnamespace
                    WHERE relation.relkind IN ('r', 'p', 'f')
                      AND lower(schema.nspname) <> ALL(:system_schemas)
                      AND NOT starts_with(lower(schema.nspname), 'pg_')
                      AND pg_catalog.has_schema_privilege(schema.oid, 'USAGE')
                      AND pg_catalog.has_table_privilege(relation.oid, 'SELECT')
                    ORDER BY schema.nspname, relation.relname
                    LIMIT 100
                """)
                rows = connection.execute(statement, {"system_schemas": sorted(SYSTEM_SCHEMAS)})
                discovered = [dict(row) for row in rows.mappings()]
            elif url.database:
                discovered = [
                    {"schema_name": url.database, "table_name": table_name}
                    for table_name in inspect(connection).get_table_names(schema=url.database)[:100]
                ]
    finally:
        engine.dispose()
    return {
        "ok": True,
        "dialect": dialect,
        "latency_ms": int((perf_counter() - started) * 1000),
        "tables": discovered,
        "message": f"Connected to {dialect} ({len(discovered)} tables discovered)",
    }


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


@router.post("/probe-preview")
async def probe_preview(body: ProbePreviewRequest, user: User, runtime: Runtime):
    _ = user
    try:
        return await asyncio.to_thread(_probe_preview_sync, runtime.settings, body.dsn, body.tables)
    except VectorError as error:
        return {
            "ok": False,
            "dialect": None,
            "latency_ms": 0,
            "tables": [],
            "message": str(error),
        }
    except Exception:
        return {
            "ok": False,
            "dialect": None,
            "latency_ms": 0,
            "tables": [],
            "message": "External database could not be reached",
        }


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


@router.patch("/{conn_id}/tables")
async def update_tables(conn_id: UUID, body: TablesUpdate, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        await lock(session, "connection", user, conn_id)
        item = await owned_connection(session, user, conn_id, write=True)
        dsn = runtime.cipher.decrypt(item.encrypted_dsn)
        url, dialect = parse_dsn(dsn)
        validate_tables(url, dialect, body.tables)
        item.tables = [table.model_dump() for table in body.tables]
        item.revision += 1
        return fields(item, PUBLIC)


@router.patch("/{conn_id}/governance")
async def update_governance(conn_id: UUID, body: GovernanceUpdate, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        await lock(session, "connection", user, conn_id)
        item = await owned_connection(session, user, conn_id, write=True)
        existing = dict(item.governance or {})
        existing_tables = dict(existing.get("tables") or {})
        for table_key, table_gov in body.tables.items():
            existing_tables[table_key] = table_gov.model_dump(exclude_none=True)
        item.governance = {"tables": existing_tables}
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
    except Exception as exc:
        status = "failed"
        msg = str(exc).lower()
        if any(
            kw in msg
            for kw in (
                "unknown column",
                "does not exist",
                "syntax error",
                "undefinedcolumn",
                "undefinedtable",
                "invalid input syntax",
                "grouping error",
                "ambiguous",
            )
        ):
            issue = VectorError(
                "sql_query_error",
                "SQL query failed validation against the database schema",
                422,
            )
        else:
            issue = VectorError(
                "query_failed", "External database could not complete the query", 502
            )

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
    # The evaluation and asset dashboards share telemetry. SQL text and results stay out of it.
    await runtime.telemetry.record_trace(
        user_id=user,
        kind="sql_query",
        status=status,
        query="Read-only database query",
        latency_ms=duration,
    )
    if issue:
        raise issue from None
    masked = _mask_query_result(result, snapshot.governance)
    return {**masked, "row_count": row_count, "duration_ms": duration}
