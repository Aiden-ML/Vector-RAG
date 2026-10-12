"""Create PostgreSQL async sessions and transaction-scoped advisory locks."""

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
    """Return an async engine and session factory with parameter logging disabled."""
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
    """Serialize a logical resource until the caller's PostgreSQL transaction ends."""
    lock_key = ":".join((scope, *map(str, identity)))
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))"),
        {"identity": lock_key},
    )


@asynccontextmanager
async def locked_session(engine: AsyncEngine, scope: str, *identity: object):
    """Hold a PostgreSQL session lock across short transactions and remote I/O.

    Callers must close each transaction before awaiting a remote service.
    The dedicated connection keeps the same advisory-lock identity throughout.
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
            # Never return a connection with a session-level lock to the pool.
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
