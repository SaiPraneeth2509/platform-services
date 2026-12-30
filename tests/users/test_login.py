import jwt
from argon2 import PasswordHasher
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

# The same secret the client fixture gives the app (tests/conftest.py).
TEST_SECRET = "test-only-" + "x" * 64

ANA = {"email": "ana@example.com", "password": "correct horse battery"}


async def sign_up_ana(client: AsyncClient) -> str:
    response = await client.post("/v1/users", json={**ANA, "display_name": "Ana"})
    user_id: str = response.json()["id"]
    return user_id


async def test_the_right_password_returns_a_token_for_that_user(
    client: AsyncClient,
) -> None:
    user_id = await sign_up_ana(client)

    response = await client.post("/v1/auth/login", json=ANA)

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    claims = jwt.decode(body["access_token"], TEST_SECRET, algorithms=["HS256"])
    assert claims["sub"] == user_id
    assert claims["iss"] == "platform-users"
    assert claims["exp"] - claims["iat"] == 900
    # A new session each login, and a refresh token for it.
    assert {"sid", "jti"} <= set(claims)
    assert len(body["refresh_token"]) == 43


async def test_wrong_password_and_unknown_email_get_identical_401s(
    client: AsyncClient,
) -> None:
    await sign_up_ana(client)

    wrong_password = await client.post(
        "/v1/auth/login", json={**ANA, "password": "not the right one"}
    )
    unknown_email = await client.post(
        "/v1/auth/login", json={**ANA, "email": "nobody@example.com"}
    )

    assert wrong_password.status_code == unknown_email.status_code == 401
    # Byte for byte, so nothing in the body reveals which case it was.
    assert wrong_password.content == unknown_email.content
    assert wrong_password.json() == {"detail": "invalid email or password"}


async def test_the_email_can_be_typed_in_another_case(client: AsyncClient) -> None:
    await sign_up_ana(client)

    response = await client.post(
        "/v1/auth/login", json={**ANA, "email": " Ana@Example.COM "}
    )

    assert response.status_code == 200


async def test_a_malformed_body_returns_422(client: AsyncClient) -> None:
    response = await client.post("/v1/auth/login", json={"email": "ana@example.com"})

    assert response.status_code == 422


async def test_a_hash_with_old_settings_is_upgraded_at_login(
    client: AsyncClient, database_url: str
) -> None:
    await sign_up_ana(client)
    # Pretend Ana signed up when the settings were weaker.
    old_hash = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(
        ANA["password"]
    )
    await set_password_hash(database_url, ANA["email"], old_hash)

    response = await client.post("/v1/auth/login", json=ANA)

    assert response.status_code == 200
    new_hash = await get_password_hash(database_url, ANA["email"])
    assert new_hash.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    # And the new hash still works.
    assert (await client.post("/v1/auth/login", json=ANA)).status_code == 200


async def set_password_hash(database_url: str, email: str, value: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.begin() as connection:  # begin() commits at the end
        await connection.execute(
            text("UPDATE users.users SET password_hash = :h WHERE email = :e"),
            {"h": value, "e": email},
        )
    await engine.dispose()


async def get_password_hash(database_url: str, email: str) -> str:
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.connect() as connection:
        value = await connection.scalar(
            text("SELECT password_hash FROM users.users WHERE email = :e"),
            {"e": email},
        )
    await engine.dispose()
    assert isinstance(value, str)
    return value
