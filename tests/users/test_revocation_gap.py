"""Users v2's break-it (docs/design/users-v2.md): the server can't end a session.

These tests pass because of the gap. Users v2 replaces them: after it, a
logged-out token fails at once, and access tokens live 15 minutes, not 60.
"""

import uuid
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient

from app.users.tokens import create_access_token

# The same secret the client fixture gives the app (tests/conftest.py).
TEST_SECRET = "test-only-" + "x" * 64

ANA = {"email": "ana@example.com", "password": "correct horse battery"}


async def log_in_as_ana(client: AsyncClient) -> str:
    """Creates Ana and returns a token for her."""
    await client.post("/v1/users", json={**ANA, "display_name": "Ana"})
    response = await client.post("/v1/auth/login", json=ANA)
    token: str = response.json()["access_token"]
    return token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_there_is_no_way_to_log_out(client: AsyncClient) -> None:
    token = await log_in_as_ana(client)

    response = await client.post("/v1/auth/logout", headers=bearer(token))

    assert response.status_code == 404


async def test_a_thrown_away_token_still_works(client: AsyncClient) -> None:
    token = await log_in_as_ana(client)
    assert (await client.get("/v1/users/me", headers=bearer(token))).status_code == 200

    # "Logging out" today: the client forgets the token. Nothing is sent, so
    # the server never knows. A thief who copied it replays it.
    stolen = token

    replay = await client.get("/v1/users/me", headers=bearer(stolen))

    assert replay.status_code == 200
    assert replay.json()["email"] == ANA["email"]


async def test_a_token_works_for_its_whole_60_minutes(client: AsyncClient) -> None:
    token = await log_in_as_ana(client)
    me = await client.get("/v1/users/me", headers=bearer(token))
    ana_id = uuid.UUID(me.json()["id"])
    now = datetime.now(UTC)

    # Tokens issued as if Ana logged in 59 and 61 minutes ago.
    almost_an_hour = create_access_token(
        ana_id, TEST_SECRET, now - timedelta(minutes=59)
    )
    over_an_hour = create_access_token(ana_id, TEST_SECRET, now - timedelta(minutes=61))

    late = await client.get("/v1/users/me", headers=bearer(almost_an_hour))
    expired = await client.get("/v1/users/me", headers=bearer(over_an_hour))

    # The only thing that ends a session is exp: up to 60 minutes after login.
    assert late.status_code == 200
    assert expired.status_code == 401
