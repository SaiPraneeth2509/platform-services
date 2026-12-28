"""The auth dependency, tested on a tiny app of its own: no database needed."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.users.auth import CurrentUserId
from app.users.tokens import create_access_token

SECRET = "s" * 64
USER_ID = uuid.UUID("01a29a6f-9156-7373-8983-51a7cbe9d8e6")


@pytest.fixture
async def whoami() -> AsyncIterator[AsyncClient]:
    app = FastAPI()
    app.state.settings = Settings(
        database_url="unused", jwt_secret=SECRET, redis_url="unused"
    )

    @app.get("/whoami")
    async def who(user_id: CurrentUserId) -> dict[str, str]:
        return {"user_id": str(user_id)}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def claims(**changes: object) -> dict[str, object]:
    now = datetime.now(UTC)
    valid: dict[str, object] = {
        "sub": str(USER_ID),
        "iat": now,
        "exp": now + timedelta(minutes=60),
        "iss": "platform-users",
    }
    return {**valid, **changes}


async def test_a_valid_token_gives_its_user_id(whoami: AsyncClient) -> None:
    response = await whoami.get(
        "/whoami", headers=bearer(create_access_token(USER_ID, SECRET))
    )

    assert response.status_code == 200
    assert response.json() == {"user_id": str(USER_ID)}


def _without(name: str) -> dict[str, object]:
    token_claims = claims()
    del token_claims[name]
    return token_claims


BAD_HEADERS = {
    "no header": {},
    "not a bearer token": {"Authorization": "Basic YW5hOnB3"},
    "garbage": bearer("not-a-jwt"),
    "signed with another key": bearer(
        create_access_token(USER_ID, "another-key-" + "k" * 64)
    ),
    "expired": bearer(
        # Issued 2 hours ago, so it expired 1 hour ago: the clock moved forward.
        create_access_token(USER_ID, SECRET, now=datetime.now(UTC) - timedelta(hours=2))
    ),
    "alg none, no signature": bearer(jwt.encode(claims(), None, algorithm="none")),
    "another issuer": bearer(
        jwt.encode(claims(iss="someone-else"), SECRET, algorithm="HS256")
    ),
    "no exp": bearer(jwt.encode(_without("exp"), SECRET, algorithm="HS256")),
    "sub is not a user ID": bearer(
        jwt.encode(claims(sub="admin"), SECRET, algorithm="HS256")
    ),
}


@pytest.mark.parametrize("headers", BAD_HEADERS.values(), ids=BAD_HEADERS.keys())
async def test_a_bad_token_returns_401(
    whoami: AsyncClient, headers: dict[str, str]
) -> None:
    response = await whoami.get("/whoami", headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {"detail": "not authenticated"}
