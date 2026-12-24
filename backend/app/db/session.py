# Copyright (c) 2026 Dilip Sahu. All Rights Reserved.
# Proprietary and confidential. Unauthorized copying, modification,
# or distribution of this file, via any medium, is strictly prohibited.

"""Async SQLAlchemy engine and session dependency."""

from collections.abc import AsyncGenerator
import uuid
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from app.config import get_settings


def create_engine_and_sessionmaker(
    database_url: str | None = None,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Create an async engine and sessionmaker for the given database URL."""
    url = database_url or get_settings().database_url
    engine = create_async_engine(url, echo=False, pool_pre_ping=True)
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return engine, session_factory


engine, async_session_factory = create_engine_and_sessionmaker()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session."""
    async with async_session_factory() as session:
        yield session


async def set_tenant_rls(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    """Set transaction-local app.tenant_id for PostgreSQL Row-Level Security."""
    await session.execute(
        text("SELECT set_config('app.tenant_id', :tid, true)"),
        {"tid": str(tenant_id)},
    )


async def set_bypass_rls(session: AsyncSession, enabled: bool = True) -> None:
    """Set transaction-local app.bypass_rls for trusted cross-tenant worker tasks."""
    await session.execute(
        text("SELECT set_config('app.bypass_rls', :val, true)"),
        {"val": "on" if enabled else "off"},
    )
