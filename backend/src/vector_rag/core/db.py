"""创建 PostgreSQL 异步会话并提供事务级咨询锁。"""

from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from .config import Settings


def create_sessions(settings: Settings, *, worker: bool = False):
    """返回关闭参数日志的异步数据库引擎和会话工厂。"""
    engine = create_async_engine(
        settings.database_url.get_secret_value(),
        hide_parameters=True,
        pool_pre_ping=True,
        pool_size=2 if worker else 5,
        max_overflow=0 if worker else 10,
        connect_args={"connect_timeout": 5},
    )
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def lock(session: AsyncSession, scope: str, *identity: object) -> None:
    """锁定逻辑资源，直到调用方的 PostgreSQL 事务结束。"""
    lock_key = ":".join((scope, *map(str, identity)))
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"),
        {"identity": lock_key},
    )


@asynccontextmanager
async def locked_session(engine: AsyncEngine, scope: str, *identity: object):
    """在专用连接上持有会话锁，覆盖多次短事务和外部 I/O。

    等待外部服务前必须结束当前事务。
    """
    params = {"identity": ":".join((scope, *map(str, identity)))}
    async with engine.connect() as connection:
        try:
            await connection.execute(
                text("SELECT pg_advisory_lock(hashtextextended(:identity, 0))"), params
            )
            await connection.commit()
            async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                yield session
        finally:
            # 连接仍持有会话锁时，不能将它交回连接池。
            try:
                if connection.in_transaction():
                    await connection.rollback()
                await connection.execute(
                    text("SELECT pg_advisory_unlock(hashtextextended(:identity, 0))"), params
                )
                await connection.commit()
            except BaseException:
                await connection.invalidate()
                raise
