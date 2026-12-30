from datetime import datetime

from httpx import AsyncClient
from uuid_utils.compat import uuid7

from app.users.tokens import create_access_token

# The same secret the client fixture gives the app (tests/conftest.py).
TEST_SECRET = "test-only-" + "x" * 64

ANA = {"email": "ana@example.com", "password": "correct horse battery"}


async def sign_up_and_log_in(client: AsyncClient) -> dict[str, str]:
    """Creates Ana and returns the header that authenticates as her."""
    await client.post("/v1/users", json={**ANA, "display_name": "Ana"})
    response = await client.post("/v1/auth/login", json=ANA)
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def test_get_profile_returns_the_token_holders_profile(
    client: AsyncClient,
) -> None:
    headers = await sign_up_and_log_in(client)

    response = await client.get("/v1/users/me", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"id", "email", "display_name", "created_at", "updated_at"}
    assert body["email"] == "ana@example.com"
    assert body["display_name"] == "Ana"


async def test_get_profile_without_a_token_returns_401(client: AsyncClient) -> None:
    response = await client.get("/v1/users/me")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_a_valid_token_for_a_user_that_does_not_exist_returns_401(
    client: AsyncClient,
) -> None:
    # Correctly signed, but no row has this ID (a deleted account, say).
    token = create_access_token(uuid7(), uuid7(), TEST_SECRET)

    response = await client.get(
        "/v1/users/me", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "not authenticated"}


async def test_update_changes_display_name_and_updated_at(client: AsyncClient) -> None:
    headers = await sign_up_and_log_in(client)
    before = (await client.get("/v1/users/me", headers=headers)).json()

    response = await client.patch(
        "/v1/users/me", headers=headers, json={"display_name": "  Ana Maria "}
    )

    assert response.status_code == 200
    after = response.json()
    assert after["display_name"] == "Ana Maria"  # trimmed, like at sign-up
    assert datetime.fromisoformat(after["updated_at"]) > datetime.fromisoformat(
        before["updated_at"]
    )
    assert after["created_at"] == before["created_at"]
    # And the change was saved, not just returned.
    saved = (await client.get("/v1/users/me", headers=headers)).json()
    assert saved["display_name"] == "Ana Maria"


async def test_trying_to_change_the_email_returns_422_and_changes_nothing(
    client: AsyncClient,
) -> None:
    headers = await sign_up_and_log_in(client)

    response = await client.patch(
        "/v1/users/me",
        headers=headers,
        json={"display_name": "Ana", "email": "evil@example.com"},
    )

    assert response.status_code == 422
    profile = (await client.get("/v1/users/me", headers=headers)).json()
    assert profile["email"] == "ana@example.com"


async def test_an_empty_body_returns_422(client: AsyncClient) -> None:
    headers = await sign_up_and_log_in(client)

    response = await client.patch("/v1/users/me", headers=headers, json={})

    assert response.status_code == 422


async def test_an_invalid_display_name_returns_422(client: AsyncClient) -> None:
    headers = await sign_up_and_log_in(client)

    blank = await client.patch(
        "/v1/users/me", headers=headers, json={"display_name": "   "}
    )
    too_long = await client.patch(
        "/v1/users/me", headers=headers, json={"display_name": "x" * 51}
    )

    assert (blank.status_code, too_long.status_code) == (422, 422)


async def test_update_without_a_token_returns_401(client: AsyncClient) -> None:
    response = await client.patch("/v1/users/me", json={"display_name": "Ana"})

    assert response.status_code == 401
