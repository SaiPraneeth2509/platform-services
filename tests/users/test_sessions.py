"""Sessions, refresh tokens and logout (docs/design/users-v2.md).

These replace Users v2's break-it tests: a logged-out token now fails at once,
and access tokens live 15 minutes, not 60.
"""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx import AsyncClient
from prometheus_client import REGISTRY
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from app.cache import create_redis
from app.db import create_engine, create_sessionmaker
from app.main import app
from app.users import cache
from app.users.tokens import create_access_token

# The same secret the client fixture gives the app (tests/conftest.py).
TEST_SECRET = "test-only-" + "x" * 64
ANA = {"email": "ana@example.com", "password": "correct horse battery"}
# Nothing listens on port 1, so every connection fails at once.
REDIS_UNREACHABLE = "redis://127.0.0.1:1/0"
POSTGRES_UNREACHABLE = "postgresql+asyncpg://unused@127.0.0.1:1/unused"


async def sign_up_ana(client: AsyncClient) -> None:
    await client.post("/v1/users", json={**ANA, "display_name": "Ana"})


async def log_in(client: AsyncClient) -> dict[str, str]:
    """Logs Ana in on a new "device" and returns the token response."""
    response = await client.post("/v1/auth/login", json=ANA)
    assert response.status_code == 200
    body: dict[str, str] = response.json()
    return body


def bearer(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


async def read_profile(client: AsyncClient, access_token: str) -> int:
    response = await client.get("/v1/users/me", headers=bearer(access_token))
    return response.status_code


async def refresh(
    client: AsyncClient, refresh_token: str
) -> tuple[int, dict[str, str]]:
    response = await client.post(
        "/v1/auth/refresh", json={"refresh_token": refresh_token}
    )
    return response.status_code, response.json()


def session_id(access_token: str) -> uuid.UUID:
    # Claims are only signed, not encrypted, so anyone can read them.
    claims = jwt.decode(access_token, options={"verify_signature": False})
    return uuid.UUID(claims["sid"])


def count(metric: str, result: str) -> float:
    # Counters only go up and are shared by all tests: compare before and after.
    value = REGISTRY.get_sample_value(f"{metric}_total", {"result": result})
    return value or 0.0


async def run_sql(database_url: str, sql: str, **params: object) -> None:
    """Commits a change, so the app's own connections see it."""
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)
    await engine.dispose()


# Login and refresh


async def test_login_stores_only_a_hash_of_the_refresh_token(
    client: AsyncClient, db: AsyncConnection
) -> None:
    await sign_up_ana(client)

    tokens = await log_in(client)

    stored = (
        await db.execute(text("SELECT token_hash FROM users.refresh_tokens"))
    ).all()
    expected = hashlib.sha256(tokens["refresh_token"].encode()).digest()
    assert [row.token_hash for row in stored] == [expected]


async def test_a_refresh_returns_a_new_pair_that_works(client: AsyncClient) -> None:
    await sign_up_ana(client)
    first = await log_in(client)

    status, second = await refresh(client, first["refresh_token"])

    assert status == 200
    assert second["refresh_token"] != first["refresh_token"]
    assert await read_profile(client, second["access_token"]) == 200
    # Same session: refreshing doesn't start a new login.
    assert session_id(second["access_token"]) == session_id(first["access_token"])
    # The new refresh token works in turn.
    status, _ = await refresh(client, second["refresh_token"])
    assert status == 200


async def test_reusing_a_refresh_token_revokes_the_whole_session(
    client: AsyncClient, db: AsyncConnection
) -> None:
    await sign_up_ana(client)
    stolen = await log_in(client)
    status, users_pair = await refresh(client, stolen["refresh_token"])
    assert status == 200
    reuses = count("users_refreshes", "reuse")

    # The thief replays the refresh token the user already swapped.
    status, _ = await refresh(client, stolen["refresh_token"])

    assert status == 401
    assert count("users_refreshes", "reuse") == reuses + 1
    # Both copies are now useless: the server can't tell who's the thief.
    status, _ = await refresh(client, users_pair["refresh_token"])
    assert status == 401
    assert await read_profile(client, users_pair["access_token"]) == 401
    reason = await db.scalar(text("SELECT revoked_reason FROM users.sessions"))
    assert reason == "reuse"


async def test_an_unknown_refresh_token_returns_401(client: AsyncClient) -> None:
    invalid = count("users_refreshes", "invalid")

    status, body = await refresh(client, "not-a-real-token")

    assert status == 401
    assert body == {"detail": "not authenticated"}
    assert count("users_refreshes", "invalid") == invalid + 1


async def test_an_expired_session_cannot_be_refreshed(
    client: AsyncClient, database_url: str
) -> None:
    await sign_up_ana(client)
    tokens = await log_in(client)
    # As if Ana logged in 30 days ago.
    await run_sql(database_url, "UPDATE users.sessions SET expires_at = now()")

    status, _ = await refresh(client, tokens["refresh_token"])

    assert status == 401


async def test_an_access_token_works_for_15_minutes(client: AsyncClient) -> None:
    await sign_up_ana(client)
    tokens = await log_in(client)
    me = await client.get("/v1/users/me", headers=bearer(tokens["access_token"]))
    ana_id = uuid.UUID(me.json()["id"])
    sid = session_id(tokens["access_token"])
    now = datetime.now(UTC)

    # Tokens issued as if Ana logged in 14 and 16 minutes ago.
    late = create_access_token(ana_id, sid, TEST_SECRET, now - timedelta(minutes=14))
    expired = create_access_token(ana_id, sid, TEST_SECRET, now - timedelta(minutes=16))

    assert await read_profile(client, late) == 200
    assert await read_profile(client, expired) == 401


# Logout


async def test_logout_makes_the_same_access_token_fail_at_once(
    client: AsyncClient,
) -> None:
    await sign_up_ana(client)
    tokens = await log_in(client)
    assert await read_profile(client, tokens["access_token"]) == 200

    response = await client.post(
        "/v1/auth/logout", headers=bearer(tokens["access_token"])
    )

    assert response.status_code == 204
    # The break-it's replay: a thief's copy of the token no longer works.
    assert await read_profile(client, tokens["access_token"]) == 401
    status, _ = await refresh(client, tokens["refresh_token"])
    assert status == 401


async def test_logout_on_one_device_leaves_the_other_working(
    client: AsyncClient,
) -> None:
    await sign_up_ana(client)
    phone = await log_in(client)
    laptop = await log_in(client)

    await client.post("/v1/auth/logout", headers=bearer(phone["access_token"]))

    assert await read_profile(client, phone["access_token"]) == 401
    assert await read_profile(client, laptop["access_token"]) == 200


async def test_logout_all_ends_every_session(
    client: AsyncClient, db: AsyncConnection
) -> None:
    await sign_up_ana(client)
    phone = await log_in(client)
    laptop = await log_in(client)

    response = await client.post(
        "/v1/auth/logout-all", headers=bearer(phone["access_token"])
    )

    assert response.status_code == 204
    assert await read_profile(client, phone["access_token"]) == 401
    assert await read_profile(client, laptop["access_token"]) == 401
    status, _ = await refresh(client, laptop["refresh_token"])
    assert status == 401
    reasons = (
        await db.scalars(text("SELECT revoked_reason FROM users.sessions"))
    ).all()
    assert reasons == ["logout_all", "logout_all"]


async def test_logout_returns_503_if_redis_cannot_record_it_and_a_retry_works(
    client: AsyncClient,
) -> None:
    await sign_up_ana(client)
    tokens = await log_in(client)
    working = app.state.redis
    app.state.redis = create_redis(REDIS_UNREACHABLE)

    failed = await client.post(
        "/v1/auth/logout", headers=bearer(tokens["access_token"])
    )

    assert failed.status_code == 503
    app.state.redis = working
    # Postgres has the revocation, so the refresh token is already dead.
    status, _ = await refresh(client, tokens["refresh_token"])
    assert status == 401
    retry = await client.post("/v1/auth/logout", headers=bearer(tokens["access_token"]))
    assert retry.status_code == 204
    assert await read_profile(client, tokens["access_token"]) == 401


# Redis down: the revocation check falls back to Postgres


async def test_with_redis_down_a_revoked_session_is_still_rejected(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await sign_up_ana(client)
    phone = await log_in(client)
    laptop = await log_in(client)
    await client.post("/v1/auth/logout", headers=bearer(phone["access_token"]))
    # The lifespan closes this client at the end of the test.
    monkeypatch.setattr(app.state, "redis", create_redis(REDIS_UNREACHABLE))
    fallbacks = count("users_revocation_checks", "fallback")

    assert await read_profile(client, phone["access_token"]) == 401
    assert await read_profile(client, laptop["access_token"]) == 200
    assert count("users_revocation_checks", "fallback") == fallbacks + 2


async def test_with_redis_and_postgres_down_requests_get_503(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await sign_up_ana(client)
    tokens = await log_in(client)
    monkeypatch.setattr(app.state, "redis", create_redis(REDIS_UNREACHABLE))
    monkeypatch.setattr(
        app.state,
        "sessionmaker",
        create_sessionmaker(create_engine(POSTGRES_UNREACHABLE)),
    )

    response = await client.get("/v1/users/me", headers=bearer(tokens["access_token"]))

    # Neither "accept every token" nor a crash: the request can't be checked.
    assert response.status_code == 503


async def test_the_fallback_returns_its_connection_before_the_profile_cache(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await sign_up_ana(client)
    tokens = await log_in(client)
    monkeypatch.setattr(app.state, "redis", create_redis(REDIS_UNREACHABLE))
    engine = app.state.sessionmaker.kw["bind"]
    in_use: list[int] = []

    async def record_connections_in_use(*args: object) -> None:
        # Stands in for the cache read, which can wait up to its timeout.
        in_use.append(engine.pool.checkedout())

    monkeypatch.setattr(cache, "get_profile", record_connections_in_use)

    assert await read_profile(client, tokens["access_token"]) == 200
    # 0: the revocation check's Postgres connection was given back first.
    assert in_use == [0]
