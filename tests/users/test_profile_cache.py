"""The profile cache (docs/design/users-v1.md): what's stored, and what happens
when Redis can't be reached."""

import json
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient
from prometheus_client import REGISTRY
from redis.asyncio import Redis

from app.cache import create_redis
from app.main import app
from app.users import cache

ANA = {"email": "ana@example.com", "password": "correct horse battery"}
# Nothing listens on port 1, so every command fails at once.
UNREACHABLE = "redis://127.0.0.1:1/0"


async def sign_up_and_log_in(client: AsyncClient) -> dict[str, str]:
    """Creates Ana and returns the header that authenticates as her."""
    await client.post("/v1/users", json={**ANA, "display_name": "Ana"})
    response = await client.post("/v1/auth/login", json=ANA)
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    """A separate client, to look at what the app stored."""
    redis = Redis.from_url(redis_url)
    yield redis
    await redis.aclose()


def cache_count(result: str) -> float:
    # Counters only go up and are shared by all tests, so tests compare the
    # value before and after.
    value = REGISTRY.get_sample_value("users_profile_cache_total", {"result": result})
    return value or 0.0


async def cached_key(client: AsyncClient, headers: dict[str, str]) -> str:
    response = await client.get("/v1/users/me", headers=headers)
    return f"users:v1:profile:{uuid.UUID(response.json()['id'])}"


async def test_a_read_caches_the_profile_and_the_next_read_uses_it(
    client: AsyncClient,
) -> None:
    headers = await sign_up_and_log_in(client)
    misses, hits = cache_count("miss"), cache_count("hit")

    first = await client.get("/v1/users/me", headers=headers)
    second = await client.get("/v1/users/me", headers=headers)

    assert cache_count("miss") == misses + 1
    assert cache_count("hit") == hits + 1
    assert second.content == first.content
    assert second.headers["content-type"] == "application/json"


async def test_the_cached_value_is_the_profile_and_no_password_hash(
    client: AsyncClient, redis: Redis
) -> None:
    headers = await sign_up_and_log_in(client)

    key = await cached_key(client, headers)

    stored = await redis.get(key)
    assert stored is not None
    assert set(json.loads(stored)) == {
        "id",
        "email",
        "display_name",
        "created_at",
        "updated_at",
    }


async def test_the_cached_profile_expires_after_about_5_minutes(
    client: AsyncClient, redis: Redis
) -> None:
    headers = await sign_up_and_log_in(client)

    key = await cached_key(client, headers)

    assert 270 <= await redis.ttl(key) <= 330


async def test_an_update_is_seen_by_the_next_read(client: AsyncClient) -> None:
    headers = await sign_up_and_log_in(client)
    await client.get("/v1/users/me", headers=headers)  # Now cached.

    await client.patch("/v1/users/me", headers=headers, json={"display_name": "Bo"})
    response = await client.get("/v1/users/me", headers=headers)

    assert response.json()["display_name"] == "Bo"


async def test_reads_and_updates_work_when_redis_is_unreachable(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await sign_up_and_log_in(client)
    # The app's own client, swapped for one that can't connect. The lifespan
    # closes it at the end of the test.
    monkeypatch.setattr(app.state, "redis", create_redis(UNREACHABLE))
    errors = cache_count("error")

    read = await client.get("/v1/users/me", headers=headers)
    update = await client.patch(
        "/v1/users/me", headers=headers, json={"display_name": "Bo"}
    )

    assert read.status_code == 200
    assert read.json()["display_name"] == "Ana"
    assert update.status_code == 200
    # The read's GET and SET, and the update's DEL.
    assert cache_count("error") == errors + 3


async def test_a_miss_returns_its_database_connection_before_writing_the_cache(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = await sign_up_and_log_in(client)
    engine = app.state.sessionmaker.kw["bind"]
    in_use: list[int] = []

    async def record_connections_in_use(*args: object) -> None:
        # Stands in for the cache write, which can wait up to its timeout.
        in_use.append(engine.pool.checkedout())

    monkeypatch.setattr(cache, "set_profile", record_connections_in_use)

    response = await client.get("/v1/users/me", headers=headers)

    assert response.status_code == 200
    # 0: no connection is held while Redis is slow (docs/design/users-v1.md).
    assert in_use == [0]
