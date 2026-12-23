"""The database engine, its connection pool, and the session dependency for routes."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def create_engine(database_url: str) -> AsyncEngine:
    """One engine per process. It owns the pool that every request borrows from."""
    return create_async_engine(
        database_url,
        # SQLAlchemy's defaults, written out because the design relies on them:
        # 5 connections kept open, and up to 10 more opened under load.
        pool_size=5,
        max_overflow=10,
        # Checks a connection before lending it out, so one that Postgres closed
        # (after a restart, say) is replaced instead of failing the request.
        pool_pre_ping=True,
    )


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False keeps loaded values usable after commit. Otherwise
    # reading a column after commit would query again, which can't happen
    # implicitly in async code.
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session per request, closed afterwards, which returns its connection."""
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session


# Routes declare `session: SessionDep` to get a session.
SessionDep = Annotated[AsyncSession, Depends(get_session)]
