import uuid

import pytest
from httpx import AsyncClient

from app.middleware import REQUEST_ID_HEADER

VALID_ID = "11111111-2222-4333-8444-555555555555"


async def test_creates_an_id_when_none_is_sent(client: AsyncClient) -> None:
    response = await client.get("/health")

    uuid.UUID(response.headers[REQUEST_ID_HEADER])  # Raises if it isn't a UUID.


async def test_reuses_a_valid_id(client: AsyncClient) -> None:
    response = await client.get("/health", headers={REQUEST_ID_HEADER: VALID_ID})

    assert response.headers[REQUEST_ID_HEADER] == VALID_ID


@pytest.mark.parametrize("bad_id", ["not-a-uuid", "", "a" * 5000])
async def test_replaces_an_invalid_id(client: AsyncClient, bad_id: str) -> None:
    response = await client.get("/health", headers={REQUEST_ID_HEADER: bad_id})

    returned = response.headers[REQUEST_ID_HEADER]
    assert returned != bad_id
    uuid.UUID(returned)
