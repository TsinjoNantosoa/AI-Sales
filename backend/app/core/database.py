"""Database engine and session management."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from app.core.config import get_settings
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    # Values set by the database, such as `updated_at`, come back with each INSERT and UPDATE:
    # an async session cannot fetch them later, when the row is turned into a response.
    __mapper_args__ = {"eager_defaults": True}


settings = get_settings()

engine = create_async_engine(
    settings.database_url,
    echo=settings.debug and settings.app_env == "development",
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    """Dispose / reconnect helpers — tables come from Alembic."""
    # Ensure engine is reachable
    async with engine.begin() as conn:
        await conn.run_sync(lambda _: None)


async def close_db() -> None:
    await engine.dispose()
