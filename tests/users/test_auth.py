"""The auth dependency, tested on a tiny app of its own.

Redis is real, for the revocation check. The database is never reached: the
check only uses it when Redis fails (tests/users/test_sessions.py covers that).
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.cache import create_redis
from app.config import Settings
from app.db import create_engine, create_sessionmaker
from app.users.auth import CurrentUserId
from app.users.tokens import create_access_token

SECRET = "s" * 64
USER_ID = uuid.UUID("01a29a6f-9156-7373-8983-51a7cbe9d8e6")
SESSION_ID = uuid.UUID("01a2c1d0-0000-7000-8000-000000000001")


@pytest.fixture
async def whoami(redis_url: str) -> AsyncIterator[AsyncClient]:
    app = FastAPI()
    app.state.settings = Settings(
        database_url="unused",
        jwt_secret=SECRET,
        redis_url=redis_url,
        rabbitmq_url="unused",
        email_provider_url="unused",
    )
    app.state.redis = create_redis(redis_url)
    # Never connected: nothing listens on port 1.
    engine = create_engine("postgresql+asyncpg://unused@127.0.0.1:1/unused")
    app.state.sessionmaker = create_sessionmaker(engine)

    @app.get("/whoami")
    async def who(user_id: CurrentUserId) -> dict[str, str]:
        return {"user_id": str(user_id)}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await app.state.redis.aclose()
    await engine.dispose()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def claims(**changes: object) -> dict[str, object]:
    now = datetime.now(UTC)
    valid: dict[str, object] = {
        "sub": str(USER_ID),
        "sid": str(SESSION_ID),
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=15),
        "iss": "platform-users",
    }
    return {**valid, **changes}


async def test_a_valid_token_gives_its_user_id(whoami: AsyncClient) -> None:
    response = await whoami.get(
        "/whoami", headers=bearer(create_access_token(USER_ID, SESSION_ID, SECRET))
    )

    assert response.status_code == 200
    assert response.json() == {"user_id": str(USER_ID)}


def _without(name: str) -> dict[str, object]:
    token_claims = claims()
    del token_claims[name]
    return token_claims


def _signed(token_claims: dict[str, object]) -> dict[str, str]:
    return bearer(jwt.encode(token_claims, SECRET, algorithm="HS256"))


BAD_HEADERS = {
    "no header": {},
    "not a bearer token": {"Authorization": "Basic YW5hOnB3"},
    "garbage": bearer("not-a-jwt"),
    "signed with another key": bearer(
        create_access_token(USER_ID, SESSION_ID, "another-key-" + "k" * 64)
    ),
    "expired": bearer(
        # Issued 20 minutes ago, so it expired 5 minutes ago.
        create_access_token(
            USER_ID, SESSION_ID, SECRET, now=datetime.now(UTC) - timedelta(minutes=20)
        )
    ),
    "alg none, no signature": bearer(jwt.encode(claims(), None, algorithm="none")),
    "another issuer": _signed(claims(iss="someone-else")),
    "no exp": _signed(_without("exp")),
    "sub is not a user ID": _signed(claims(sub="admin")),
    # A token from before sessions existed: it can't be revoked, so it's refused.
    "no sid": _signed(_without("sid")),
    "no jti": _signed(_without("jti")),
    "sid is not a session ID": _signed(claims(sid="all")),
}


@pytest.mark.parametrize("headers", BAD_HEADERS.values(), ids=BAD_HEADERS.keys())
async def test_a_bad_token_returns_401(
    whoami: AsyncClient, headers: dict[str, str]
) -> None:
    response = await whoami.get("/whoami", headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {"detail": "not authenticated"}
