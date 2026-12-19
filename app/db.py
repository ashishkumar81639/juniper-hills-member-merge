"""Database engine, sessions and the per-tenant write lock."""

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    s = get_settings()
    return create_async_engine(
        s.database_url,
        pool_size=s.db_pool_size,
        max_overflow=s.db_max_overflow,
        pool_pre_ping=True,
        hide_parameters=True,  # otherwise SQLAlchemy errors print member values
    )


def new_session() -> AsyncSession:
    return async_sessionmaker(get_engine(), expire_on_commit=False)()


async def get_session() -> AsyncIterator[AsyncSession]:
    """One session per request. Handlers commit explicitly."""
    async with new_session() as session:
        yield session


async def lock_tenant(session: AsyncSession, tenant_id: str) -> None:
    """Serialise writes per tenant until commit. Hashed in Postgres so every replica agrees."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:tenant, 0))"), {"tenant": tenant_id}
    )
