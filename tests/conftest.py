"""Fixtures shared by all tests."""

from collections.abc import AsyncIterator, Iterator

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool
from testcontainers.community.postgres import PostgresContainer

from app.main import app

MODULES_WITH_MIGRATIONS = ["users"]


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """Calls the app directly in memory, without starting a server."""
    # A crash in an endpoint should come back as a 500, as it would for a real user.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """A throwaway Postgres container, with every module's migrations applied."""
    # Same image as infra/docker-compose.yml, so tests match the real database.
    with PostgresContainer("postgres:16-bookworm", driver="asyncpg") as postgres:
        url = postgres.get_connection_url()
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("DATABASE_URL", url)
            for module in MODULES_WITH_MIGRATIONS:
                command.upgrade(Config("alembic.ini", ini_section=module), "head")
        yield url


@pytest.fixture
async def db(database_url: str) -> AsyncIterator[AsyncConnection]:
    """A connection whose changes are rolled back, so tests can't affect each other."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.connect() as connection:
        yield connection
        await connection.rollback()
    await engine.dispose()
