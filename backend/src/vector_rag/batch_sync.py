"""将已暂存的变更行合并成大小受限、标识稳定的文档。"""

import asyncio
import json
from collections import defaultdict

from sqlalchemy import func, select

from .catalog import queue_version, remember_original, tombstone
from .core.errors import VectorError
from .models import Document, StagedRow

MAX_BATCH_ROWS = 200


def staged_table(identity):
    """按所有者、连接、白名单表和数据源读取暂存行。"""
    return select(StagedRow).where(
        StagedRow.user_id == identity[0],
        StagedRow.connection_id == identity[1],
        StagedRow.table_name == identity[2],
        StagedRow.source_id == identity[3],
    )


async def tombstone_path(session, source, path):
    """整组行都被删除时，移除对应的逻辑文档索引。"""
    doc_id = await session.scalar(
        select(Document.id).where(
            Document.user_id == source.user_id,
            Document.source_id == source.id,
            Document.file_path == path,
        )
    )
    if doc_id is not None:
        await tombstone(session, source.user_id, doc_id)


def _pack(rows, limit):
    """按行数和序列化大小上限将记录分组为文档。"""
    packed = []
    pending = []
    size = 0
    for row in rows:
        line = (
            json.dumps(
                {"row_key": row.row_key, "data": row.data},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
            + b"\n"
        )
        if len(line) > limit:
            raise VectorError(
                "source_row_limit", "An external row exceeds the batch document limit", 422
            )
        if pending and (size + len(line) > limit or len(pending) == MAX_BATCH_ROWS):
            packed.append(pending)
            pending, size = [], 0
        pending.append((row, line))
        size += len(line)
    if pending:
        packed.append(pending)
    return packed


async def sync_batches(platform, session, source, identity, provenance, incoming, missing, lease):
    """更新受影响的批次，每个变更批次生成一个版本并入队。"""
    from .queue import fenced

    clock = platform.settings.lease_seconds
    statement = staged_table(identity)
    observed = {**incoming, **dict.fromkeys(missing)}
    if not observed:
        return
    existing = {
        row.row_key: row
        for row in await session.scalars(statement.where(StagedRow.row_key.in_(observed)))
    }
    latest = await session.scalar(statement.with_only_columns(func.max(StagedRow.index_batch))) or 0
    changed = defaultdict(dict)
    fresh = []
    for key, data in observed.items():
        row = existing.get(key)
        if row is None:
            fresh.append((key, data))
        elif (data is None and not row.is_deleted) or (
            data is not None and (row.data != data or row.is_deleted)
        ):
            changed[row.index_batch][key] = data

    if fresh:
        has_live_latest = latest and bool(
            await session.scalar(
                statement.with_only_columns(StagedRow.row_key)
                .where(StagedRow.index_batch == latest, StagedRow.is_deleted.is_(False))
                .limit(1)
            )
        )
        if not has_live_latest:
            latest += 1
        changed[latest].update(fresh)

    limit = min(platform.settings.max_upload_bytes, platform.settings.max_text_chars)
    connection_id = provenance["connection_id"]
    base_path = f"{connection_id}/{provenance['schema_name']}/{provenance['table_name']}/batches"
    for batch, mutations in sorted(changed.items()):
        await fenced(session, lease, renew_seconds=clock)
        members = {
            row.row_key: row
            for row in await session.scalars(statement.where(StagedRow.index_batch == batch))
        }
        # 原件记录写入后才将新行加入当前会话。
        for key, data in mutations.items():
            row = members.get(key)
            if data is None:
                row.is_deleted = True
            else:
                if row is None:
                    row = StagedRow(
                        user_id=identity[0],
                        connection_id=identity[1],
                        table_name=identity[2],
                        source_id=identity[3],
                        row_key=key,
                        index_batch=batch,
                    )
                    members[key] = row
                row.data = data
                row.is_deleted = False

        rows = sorted(
            (row for row in members.values() if not row.is_deleted),
            key=lambda row: (row.raw_sha256 is None, row.row_key),
        )
        pages = _pack(rows, limit)
        if not pages:
            await tombstone_path(session, source, f"{base_path}/{batch}.jsonl")
        for index, page in enumerate(pages):
            if index:
                latest += 1
            destination = latest if index else batch
            content = b"".join(line for _, line in page)
            digest = await asyncio.to_thread(platform.objects.put, source.user_id, content)
            await remember_original(session, source.user_id, digest, len(content))
            try:
                await queue_version(
                    session,
                    source,
                    f"{base_path}/{destination}.jsonl",
                    digest,
                    len(content),
                    deduplicate=True,
                    provenance={**provenance, "index_batch": destination, "row_count": len(page)},
                )
            except VectorError as error:
                if error.code != "document_deleted":
                    raise
                for row, _ in page:
                    row.is_deleted = True
            for row, _ in page:
                row.raw_sha256 = digest
                row.index_batch = destination
                session.add(row)
