"""Fixtures shared by all tests."""

from collections.abc import AsyncIterator, Iterator

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool
from testcontainers.community.postgres import PostgresContainer

from app.main import app

MODULES_WITH_MIGRATIONS = ["users"]


@pytest.fixture
async def client(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    """Calls the app directly in memory, without starting a server."""
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("JWT_SECRET", "test-only-" + "x" * 64)
    # A crash in an endpoint should come back as a 500, as it would for a real user.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    # ASGITransport doesn't run startup and shutdown, so run the lifespan here.
    # That creates the engine and the session factory, as the real server does.
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=transport, base_url="http://test") as client,
    ):
        yield client
    await _delete_all_users(database_url)


async def _delete_all_users(database_url: str) -> None:
    # Requests commit for real, so remove their rows before the next test.
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE users.users"))
    await engine.dispose()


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
