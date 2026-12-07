"""隔离启用 PEM 私钥脱敏之前写入索引的历史版本。"""

import argparse
import asyncio
import sys

from sqlalchemy import func, select, update

from .catalog import get_document, get_version
from .core.config import get_settings
from .core.db import lock
from .models import ParentChunk, ProcessingJob
from .platform import Platform
from .queue import cancel_jobs

BEGIN_PRIVATE_KEY = r"-----BEGIN ([A-Z0-9]+ )*PRIVATE KEY-----"
REDACTED_PARENT = "[Content quarantined. Rebuild this version from the original.]"


async def quarantine_private_keys(platform: Platform, *, apply: bool = False) -> int:
    """统计受影响版本，或隔离并安排按版本清除索引。

    原件保留，受影响的活动版本需由所有者重新构建后才能恢复检索。
    """
    has_key = func.upper(ParentChunk.content).op("~")(BEGIN_PRIVATE_KEY)
    async with platform.sessions() as session:
        candidates = (
            await session.execute(
                select(ParentChunk.user_id, ParentChunk.doc_id, ParentChunk.version)
                .where(has_key)
                .distinct()
            )
        ).all()
    if not apply:
        return len(candidates)

    quarantined = 0
    for owner, doc_id, number in candidates:
        async with platform.sessions.begin() as session:
            await lock(session, "document", owner, doc_id)
            document = await get_document(session, owner, doc_id)
            version = await get_version(session, owner, doc_id, number)
            scope = (
                ParentChunk.user_id == owner,
                ParentChunk.doc_id == doc_id,
                ParentChunk.version == number,
            )
            if not await session.scalar(select(ParentChunk.id).where(*scope, has_key).limit(1)):
                continue
            await cancel_jobs(
                session,
                owner,
                ProcessingJob.doc_id == doc_id,
                ProcessingJob.version == number,
            )
            await session.execute(update(ParentChunk).where(*scope).values(content=REDACTED_PARENT))
            if document.active_version == number:
                document.active_version = None
            if version.status != "deleted":
                version.status = "failed"
            version.provenance = {**version.provenance, "quarantined_private_key": True}
            session.add(ProcessingJob(user_id=owner, doc_id=doc_id, version=number, kind="delete"))
            quarantined += 1
    return quarantined


async def _run(apply: bool) -> None:
    platform = Platform(get_settings())
    try:
        count = await quarantine_private_keys(platform, apply=apply)
        verb = "Quarantined and queued for erasure" if apply else "Found"
        print(f"{verb}: {count} affected indexed version(s)")
    finally:
        await platform.close()


def main() -> None:
    """默认仅报告受影响版本，明确指定执行时才写入变更。"""
    parser = argparse.ArgumentParser(description="Audit and quarantine historical PEM key exposure")
    parser.add_argument("--apply", action="store_true", help="Quarantine and queue index erasure")
    args = parser.parse_args()
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        asyncio.run(_run(args.apply), loop_factory=loop_factory)
    except Exception as error:
        parser.exit(1, f"Historical index remediation failed ({type(error).__name__})\n")
