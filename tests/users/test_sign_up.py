import asyncio
import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

VALID = {
    "email": "ana@example.com",
    "password": "correct horse battery",
    "display_name": "Ana",
}


async def sign_up(client: AsyncClient, **changes: Any) -> Any:
    return await client.post("/v1/users", json={**VALID, **changes})


async def test_sign_up_returns_the_profile_and_no_password(client: AsyncClient) -> None:
    response = await sign_up(client)

    assert response.status_code == 201
    assert response.headers["location"] == "/v1/users/me"
    body = response.json()
    assert set(body) == {"id", "email", "display_name", "created_at"}
    assert body["email"] == "ana@example.com"
    assert body["display_name"] == "Ana"
    assert uuid.UUID(body["id"]).version == 7


async def test_email_is_trimmed_and_lowercased(client: AsyncClient) -> None:
    response = await sign_up(client, email="  Ana@Example.COM ")

    assert response.status_code == 201
    assert response.json()["email"] == "ana@example.com"


async def test_the_password_is_stored_as_an_argon2_hash(
    client: AsyncClient, db: AsyncConnection
) -> None:
    await sign_up(client)

    stored = await db.scalar(
        text("SELECT password_hash FROM users.users WHERE email = 'ana@example.com'")
    )

    assert stored.startswith("$argon2id$")
    assert VALID["password"] not in stored


async def test_a_duplicate_email_returns_409(client: AsyncClient) -> None:
    await sign_up(client)

    response = await sign_up(client)

    assert response.status_code == 409
    assert response.json() == {"detail": "email already registered"}


async def test_the_same_email_in_another_case_returns_409(client: AsyncClient) -> None:
    await sign_up(client, email="ana@example.com")

    response = await sign_up(client, email="Ana@example.com")

    assert response.status_code == 409


async def test_concurrent_duplicate_sign_ups_give_one_201_and_one_409(
    client: AsyncClient,
) -> None:
    # Both requests run at the same time, so neither can see the other's row
    # before inserting. Only the unique constraint can stop the second one.
    first, second = await asyncio.gather(sign_up(client), sign_up(client))

    assert sorted([first.status_code, second.status_code]) == [201, 409]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("email", "not-an-email"),
        ("password", "x" * 11),
        ("password", "x" * 129),
        ("display_name", "   "),
        ("display_name", "x" * 51),
    ],
)
async def test_invalid_fields_return_422(
    client: AsyncClient, field: str, value: str
) -> None:
    response = await sign_up(client, **{field: value})

    assert response.status_code == 422


async def test_passwords_at_the_length_limits_are_accepted(
    client: AsyncClient,
) -> None:
    short = await sign_up(client, email="a@example.com", password="x" * 12)
    long = await sign_up(client, email="b@example.com", password="x" * 128)

    assert (short.status_code, long.status_code) == (201, 201)


async def test_unknown_fields_are_rejected(client: AsyncClient) -> None:
    response = await sign_up(client, is_admin=True)

    assert response.status_code == 422
