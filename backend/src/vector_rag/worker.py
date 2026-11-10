"""Run PostgreSQL-backed document and ingestion jobs in a separate process."""

import asyncio
import logging
import sys
from contextlib import suppress
from datetime import timedelta

from sqlalchemy import func, select

from .core.config import get_settings
from .core.db import lock
from .core.errors import VectorError
from .indexing import delete_points, index_document, project_document
from .platform import Platform
from .queue import Lease, LeaseLost, claim, complete_failure, fenced

log = logging.getLogger(__name__)


async def _heartbeat(platform: Platform, lease: Lease) -> None:
    seconds = platform.settings.lease_seconds
    while True:
        await asyncio.sleep(seconds / 4)
        async with platform.sessions.begin() as session:
            await fenced(session, lease, renew_seconds=seconds)


async def _fail(platform: Platform, lease: Lease, error: Exception) -> None:
    code = error.code if isinstance(error, VectorError) else "processing_failed"
    async with platform.sessions.begin() as session:
        if lease.doc_id:
            await lock(session, "document", lease.user_id, lease.doc_id)
        job = await fenced(session, lease)
        now = await session.scalar(select(func.clock_timestamp()))
        if job.attempts >= platform.settings.max_attempts or (
            isinstance(error, VectorError) and error.status < 500
        ):
            await complete_failure(session, job, code, now)
        else:
            job.status = "pending"
            job.error_code = code
            job.available_at = now + timedelta(seconds=min(60, 2**job.attempts))
            job.lease_expires_at = None
    log.warning("Job %s ended its attempt with %s (%s)", lease.job_id, code, type(error).__name__)


async def _dispatch(platform: Platform, lease: Lease) -> None:
    if lease.kind == "sync":
        from .db_sync import sync_table

        await sync_table(platform, lease)
    elif lease.kind == "memory_extract":
        from .agent.memory_queue import process_memory_job

        await process_memory_job(platform, lease)
    elif lease.kind == "agent_task":
        from .agent.memory_queue import process_agent_task_job

        await process_agent_task_job(platform, lease)
    elif lease.kind == "eval_run":
        await platform.eval_center.process_eval_job(lease)
    else:
        handler = {"index": index_document, "project": project_document, "delete": delete_points}
        await handler[lease.kind](platform, lease)


async def run_once(platform: Platform) -> bool:
    """Process one job. Return false if no lease was available."""
    async with platform.sessions.begin() as session:
        lease = await claim(
            session, platform.settings.lease_seconds, platform.settings.max_attempts
        )
    if lease is None:
        return False

    worker = asyncio.create_task(_dispatch(platform, lease))
    heartbeat = asyncio.create_task(_heartbeat(platform, lease))
    try:
        done, _ = await asyncio.wait({worker, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
        if worker in done:
            await worker
        else:
            await heartbeat
    except LeaseLost:
        pass
    except Exception as error:
        if not worker.done():
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        with suppress(LeaseLost):
            await _fail(platform, lease, error)
    finally:
        for task in (worker, heartbeat):
            if not task.done():
                task.cancel()
        await asyncio.gather(worker, heartbeat, return_exceptions=True)
    return True


async def run() -> None:
    """Process the queue until interrupted, recovering across transient service errors."""
    platform = Platform(get_settings(), worker=True)
    try:
        await platform.ensure_vectors()
        while True:
            try:
                if not await run_once(platform):
                    await asyncio.sleep(0.5)
            except Exception as error:
                log.error("Worker iteration failed (%s)", type(error).__name__)
                await asyncio.sleep(2)
    finally:
        await platform.close()


def main() -> None:
    """Run the console worker with sanitized operational logs."""
    logging.basicConfig(level=logging.INFO)
    with suppress(KeyboardInterrupt):
        loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        asyncio.run(run(), loop_factory=loop_factory)


if __name__ == "__main__":
    main()
