"""Use dlt's SQL source and incremental extractor with Vector's PostgreSQL queue."""

import asyncio
import json
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from uuid import UUID

import dlt
from dlt.common import json as dlt_json
from dlt.sources.sql_database import sql_table
from sqlalchemy import and_, column, inspect, or_, select, table

from .batch_sync import staged_table, sync_batches, tombstone_path
from .catalog import get_source, queue_version, remember_original
from .core.db import lock
from .core.errors import VectorError, not_found
from .external_db import TableAccess, read_engine
from .models import DBConnection, ProcessingJob, StagedRow, Watermark
from .platform import Platform
from .queue import Lease, fenced, finish

BATCH_ROWS = 200
MAX_RECONCILE_KEYS = 200_000


def table_key(table: TableAccess) -> str:
    """Return the allowlist identity used for staging and scheduling."""
    return f"{table.schema_name}.{table.table_name}"


def configured_table(connection: DBConnection, key: str) -> TableAccess:
    """Resolve an enabled incremental table from the current connection revision."""
    for item in connection.tables:
        # Connections registered before batch indexing keep their existing document identities.
        table = TableAccess.model_validate({"index_mode": "rows", **item})
        if table_key(table) == key:
            if not table.watermark:
                raise VectorError("watermark_required", "Configure a watermark before syncing", 422)
            return table
    raise VectorError("table_unavailable", "Table is outside the connection allowlist", 422)


async def owned_connection(
    session, user: str, conn_id: UUID, *, write=False, share=False
) -> DBConnection:
    """Load a live connection for this user with optional access serialization."""
    query = select(DBConnection).where(
        DBConnection.user_id == user, DBConnection.id == conn_id, DBConnection.is_deleted.is_(False)
    )
    connection = await session.scalar(
        query.with_for_update(read=share) if write or share else query
    )
    if connection is None:
        raise not_found()
    return connection


def _primary_key(connection, spec: TableAccess) -> list[str]:
    inspection = inspect(connection)
    if spec.table_name not in inspection.get_table_names(spec.schema_name):
        raise VectorError("table_unavailable", "An allowlisted base table could not be found", 422)
    primary = inspection.get_pk_constraint(spec.table_name, spec.schema_name).get(
        "constrained_columns"
    )
    if not primary:
        raise VectorError("primary_key_required", "Incremental tables require a primary key", 422)
    return primary


def _snapshot_keys(platform: Platform, dsn, spec: TableAccess) -> set[str]:
    """Read a bounded primary-key snapshot using the same read-only source connection."""
    engine, _ = read_engine(platform.settings, dsn)
    try:
        with engine.begin() as connection:
            primary = _primary_key(connection, spec)
            source_table = table(
                spec.table_name, *(column(key) for key in primary), schema=spec.schema_name
            )
            with connection.execution_options(yield_per=2000).execute(
                select(source_table).limit(MAX_RECONCILE_KEYS + 1)
            ) as result:
                keys = {
                    sha256(dlt_json.typed_dumps(list(row)).encode()).hexdigest() for row in result
                }
            if len(keys) > MAX_RECONCILE_KEYS:
                raise VectorError(
                    "key_snapshot_limit", "The table exceeds the reconciliation key limit", 422
                )
            return keys
    finally:
        engine.dispose()


def _extract(platform: Platform, dsn, spec: TableAccess, checkpoint: str | None):
    engine, _ = read_engine(platform.settings, dsn)
    try:
        with engine.connect() as connection, connection.begin():
            primary = _primary_key(connection, spec)
        cursor = dlt_json.typed_loads(checkpoint) if checkpoint else None

        def page(query, table, _incremental, _source_engine):
            watermark = table.c[spec.watermark]
            columns = [watermark, *(table.c[column] for column in primary)]
            query = query.where(watermark.is_not(None))
            if cursor:
                # Compare by watermark and primary key so a page can end inside a tie.
                clauses = [
                    and_(
                        *(columns[before] == cursor[before] for before in range(index)),
                        column > cursor[index],
                    )
                    for index, column in enumerate(columns)
                ]
                query = query.where(or_(*clauses))
            return query.order_by(None).order_by(*columns).limit(BATCH_ROWS)

        incremental = dlt.sources.incremental(
            spec.watermark,
            initial_value=cursor[0] if cursor else None,
            primary_key=primary,
            row_order="asc",
            on_cursor_value_missing="exclude",
        )
        resource = sql_table(
            credentials=engine,
            table=spec.table_name,
            schema=spec.schema_name,
            incremental=incremental,
            query_adapter_callback=page,
            chunk_size=BATCH_ROWS,
            reflection_level="minimal",
        )
        rows = list(resource)
        if not rows:
            return [], checkpoint
        if not isinstance(rows[-1][spec.watermark], (int, str, datetime, date, Decimal)):
            raise VectorError(
                "invalid_watermark", "Use an ordered number, text, date or timestamp watermark", 422
            )
        next_cursor = dlt_json.typed_dumps(
            [rows[-1][spec.watermark], *(rows[-1][column] for column in primary)]
        )
        return [
            (dlt_json.typed_dumps([row[column] for column in primary]), row) for row in rows
        ], next_cursor
    finally:
        engine.dispose()


def _prepare_rows(platform: Platform, user: str, rows: list) -> list:
    prepared = []
    for primary, row in rows:
        serialized = dlt_json.dumps(row, sort_keys=True, pretty=True).encode()
        if len(serialized) > min(
            platform.settings.max_upload_bytes, platform.settings.max_text_chars
        ):
            raise VectorError(
                "source_row_limit", "An external row exceeds the configured size limit", 422
            )
        key = sha256(primary.encode()).hexdigest()
        digest = platform.objects.put(user, serialized)
        prepared.append((key, digest, len(serialized), json.loads(serialized)))
    return prepared


async def sync_table(platform: Platform, lease: Lease) -> None:
    """Extract a bounded dlt page and commit its watermark, staging and queue together."""
    user = lease.user_id
    identity = (user, lease.connection_id, lease.table_name, lease.source_id)
    async with platform.sessions() as session:
        connection = await owned_connection(session, user, lease.connection_id)
        await get_source(session, user, lease.source_id)
        spec = configured_table(connection, lease.table_name)
        dsn = platform.cipher.decrypt(connection.encrypted_dsn)
        revision = connection.revision
        watermark = await session.get(Watermark, identity)
        previous = watermark.value if watermark and watermark.revision == revision else None

    try:
        rows, next_cursor = await asyncio.to_thread(_extract, platform, dsn, spec, previous)
        keys = (
            await asyncio.to_thread(_snapshot_keys, platform, dsn, spec)
            if lease.reconcile_deleted and len(rows) < BATCH_ROWS
            else None
        )
        rows_to_stage = (
            [(key, data) for key, data in rows if sha256(key.encode()).hexdigest() in keys]
            if keys is not None
            else rows
        )
        prepared = (
            await asyncio.to_thread(_prepare_rows, platform, user, rows_to_stage)
            if spec.index_mode == "rows"
            else []
        )
        incoming = (
            {
                sha256(key.encode()).hexdigest(): json.loads(dlt_json.dumps(data))
                for key, data in rows_to_stage
            }
            if spec.index_mode == "batch"
            else {}
        )
    except VectorError:
        raise
    except Exception:
        raise VectorError(
            "database_sync_failed", "The external table could not be extracted", 503
        ) from None
    async with platform.sessions.begin() as session:
        await lock(session, "connection", user, lease.connection_id)
        connection = await owned_connection(session, user, lease.connection_id, write=True)
        if connection.revision != revision:
            raise VectorError("connection_changed", "The connection changed during extraction", 409)
        source = await get_source(session, user, lease.source_id, write=True)
        job = await fenced(session, lease, renew_seconds=platform.settings.lease_seconds)
        watermark = await session.get(Watermark, identity, with_for_update=True)
        current = watermark.value if watermark and watermark.revision == revision else None
        if current != previous:
            raise VectorError(
                "sync_checkpoint_changed", "A concurrent sync advanced the checkpoint", 503
            )
        staged = staged_table(identity)
        different_mode = (
            StagedRow.index_batch.is_(None)
            if spec.index_mode == "batch"
            else StagedRow.index_batch.is_not(None)
        )
        if await session.scalar(
            staged.with_only_columns(StagedRow.row_key).where(different_mode).limit(1)
        ):
            raise VectorError(
                "index_mode_changed", "This source already uses a different document layout", 409
            )
        missing = set()
        if keys is not None:
            active_keys = await session.scalars(
                staged.with_only_columns(StagedRow.row_key).where(StagedRow.is_deleted.is_(False))
            )
            missing = set(active_keys) - keys
        provenance = {
            "connection_id": str(lease.connection_id),
            "connection_revision": revision,
            "schema_name": spec.schema_name,
            "table_name": spec.table_name,
        }
        if spec.index_mode == "batch":
            await sync_batches(
                platform, session, source, identity, provenance, incoming, missing, lease
            )
        else:
            await _sync_legacy_rows(
                platform, session, source, identity, provenance, prepared, missing, lease
            )
        if watermark is None:
            watermark = Watermark(
                user_id=user,
                connection_id=lease.connection_id,
                table_name=lease.table_name,
                source_id=source.id,
            )
            session.add(watermark)
        watermark.value = next_cursor
        watermark.revision = revision
        connection.health = "online"
        if len(rows) == BATCH_ROWS:
            session.add(
                ProcessingJob(
                    user_id=user,
                    connection_id=lease.connection_id,
                    source_id=source.id,
                    table_name=lease.table_name,
                    kind="sync",
                    reconcile_deleted=lease.reconcile_deleted,
                )
            )
        await fenced(session, lease)
        await finish(session, job)


async def _sync_legacy_rows(
    platform, session, source, identity, provenance, prepared, missing, lease
):
    """Preserve row document identities for connections created before batch indexing."""
    base = f"{lease.connection_id}/{provenance['schema_name']}/{provenance['table_name']}"
    row_updates = [*prepared, *((key, None, 0, None) for key in sorted(missing))]
    for position, (key, digest, length, data) in enumerate(row_updates):
        if position % 16 == 0:
            await fenced(session, lease, renew_seconds=platform.settings.lease_seconds)
        row = await session.get(StagedRow, (*identity, key))
        path = f"{base}/{key}.json"
        if data is None:
            row.is_deleted = True
            await tombstone_path(session, source, path)
            continue
        if row is not None and row.raw_sha256 == digest:
            continue
        await remember_original(session, source.user_id, digest, length)
        if row is None:
            row = StagedRow(
                user_id=source.user_id,
                connection_id=lease.connection_id,
                table_name=lease.table_name,
                source_id=source.id,
                row_key=key,
            )
            session.add(row)
        row.raw_sha256 = digest
        row.data = data
        try:
            await queue_version(
                session,
                source,
                path,
                digest,
                length,
                deduplicate=True,
                provenance={**provenance, "row_key": key},
            )
        except VectorError as error:
            if error.code != "document_deleted":
                raise
            row.is_deleted = True
