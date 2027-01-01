"""Fixtures shared by all tests."""

import asyncio
from collections.abc import AsyncIterator, Iterator

import pytest
import uvicorn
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
from fakes import email_provider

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


@pytest.fixture
async def fake_email_url() -> AsyncIterator[str]:
    """The fake email provider on a real port, with default settings and no
    counts. A real connection is needed to drop a caller mid-send, and for the
    app's own HTTP client to reach it."""
    email_provider.control = email_provider.Control()
    email_provider.stats = email_provider.Stats()
    # Port 0: the system picks a free one.
    config = uvicorn.Config(
        email_provider.app, host="127.0.0.1", port=0, log_level="warning"
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    # uvicorn offers only a flag, no event, to say it's listening.
    while not server.started:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    await task
