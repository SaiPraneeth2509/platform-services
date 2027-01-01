"""Fixtures shared by all tests."""

from collections.abc import AsyncIterator, Iterator

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from app.main import app

MODULES_WITH_MIGRATIONS = ["users"]


@pytest.fixture
async def client(
    database_url: str, redis_url: str, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    """Calls the app directly in memory, without starting a server."""
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("JWT_SECRET", "test-only-" + "x" * 64)
    monkeypatch.setenv("REDIS_URL", redis_url)
    # Required at startup, but nothing connects to them yet. Port 1 has no
    # listener, so a test that uses them by mistake fails at once.
    monkeypatch.setenv("RABBITMQ_URL", "amqp://guest:guest@127.0.0.1:1//")
    monkeypatch.setenv("EMAIL_PROVIDER_URL", "http://127.0.0.1:1")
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
    await _delete_all_cached(redis_url)


async def _delete_all_users(database_url: str) -> None:
    # Requests commit for real, so remove their rows before the next test.
    # CASCADE also empties the tables that point to users: sessions and tokens.
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE users.users CASCADE"))
    await engine.dispose()


async def _delete_all_cached(redis_url: str) -> None:
    # Cached profiles and revoked sessions would outlive the users deleted above.
    redis = Redis.from_url(redis_url)
    await redis.flushdb()
    await redis.aclose()


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    """A throwaway Redis container."""
    # Same image as infra/docker-compose.yml.
    with RedisContainer("redis:8-alpine") as redis:
        host = redis.get_container_host_ip()
        port = redis.get_exposed_port(6379)
        yield f"redis://{host}:{port}/0"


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
