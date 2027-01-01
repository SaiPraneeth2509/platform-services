"""The fake provider counts correctly, because the lost-and-duplicate numbers
are read from it."""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
import uvicorn
from httpx import ASGITransport, AsyncClient

from fakes import email_provider
from fakes.email_provider import app

EMAIL = {"to": "ana@example.com", "subject": "Hello", "text": "Hi Ana"}


@pytest.fixture(autouse=True)
def fresh_provider() -> None:
    """Every test starts with default settings and no counts."""
    email_provider.control = email_provider.Control()
    email_provider.stats = email_provider.Stats()


@pytest.fixture
async def provider() -> AsyncIterator[AsyncClient]:
    """Calls the fake in memory."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://fake") as client:
        yield client


@pytest.fixture
async def provider_url() -> AsyncIterator[str]:
    """The fake on a real port. Only a real connection can be dropped mid-call."""
    # Port 0: the system picks a free one.
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    # uvicorn offers only a flag, no event, to say it's listening.
    while not server.started:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    await task


async def set_control(client: AsyncClient, **settings: object) -> None:
    response = await client.put("/control", json=settings)
    assert response.status_code == 200


async def stats(client: AsyncClient) -> dict[str, int]:
    response = await client.get("/stats")
    result: dict[str, int] = response.json()
    return result


async def test_a_send_returns_an_id_and_counts_one_email(
    provider: AsyncClient,
) -> None:
    response = await provider.post(
        "/v1/send", json=EMAIL, headers={"Idempotency-Key": "n1"}
    )

    assert response.status_code == 200
    assert len(response.json()["id"]) == 32
    counts = await stats(provider)
    assert counts["calls"] == 1
    assert counts["accepted"] == 1
    assert counts["unique"] == 1
    assert counts["duplicates"] == 0


async def test_it_counts_the_email_between_the_two_waits(
    provider: AsyncClient,
) -> None:
    await set_control(provider, accept_delay_ms=300, reply_delay_ms=300)

    send = asyncio.create_task(provider.post("/v1/send", json=EMAIL))
    await asyncio.sleep(0.15)
    during_first_wait = (await stats(provider))["accepted"]
    await asyncio.sleep(0.3)
    during_second_wait = (await stats(provider))["accepted"]
    response = await send

    assert during_first_wait == 0
    assert during_second_wait == 1
    assert response.status_code == 200


async def test_a_caller_gone_during_the_first_wait_sends_nothing(
    provider_url: str,
) -> None:
    async with AsyncClient(base_url=provider_url) as client:
        await set_control(client, accept_delay_ms=500)
        with pytest.raises(httpx.ReadTimeout):
            await client.post("/v1/send", json=EMAIL, timeout=0.2)
        await asyncio.sleep(0.5)  # Let the fake finish its first wait.

        counts = await stats(client)

    assert counts["abandoned"] == 1
    assert counts["accepted"] == 0


async def test_a_caller_gone_during_the_second_wait_still_sent_it(
    provider_url: str,
) -> None:
    async with AsyncClient(base_url=provider_url) as client:
        await set_control(client, reply_delay_ms=500)
        with pytest.raises(httpx.ReadTimeout):
            await client.post("/v1/send", json=EMAIL, timeout=0.2)

        counts = await stats(client)

    assert counts["accepted"] == 1
    assert counts["abandoned"] == 0


async def test_a_repeated_key_is_sent_twice_when_keys_are_ignored(
    provider: AsyncClient,
) -> None:
    for _ in range(2):
        await provider.post("/v1/send", json=EMAIL, headers={"Idempotency-Key": "n1"})

    counts = await stats(provider)

    assert counts["accepted"] == 2
    assert counts["unique"] == 1
    assert counts["duplicates"] == 1


async def test_a_repeated_key_is_sent_once_when_keys_are_honoured(
    provider: AsyncClient,
) -> None:
    await set_control(provider, honour_keys=True)

    first, second = [
        await provider.post("/v1/send", json=EMAIL, headers={"Idempotency-Key": "n1"})
        for _ in range(2)
    ]

    assert second.json()["id"] == first.json()["id"]
    counts = await stats(provider)
    assert counts["accepted"] == 1
    assert counts["suppressed"] == 1
    assert counts["duplicates"] == 0


async def test_a_failure_is_answered_at_once_and_sends_nothing(
    provider: AsyncClient,
) -> None:
    await set_control(provider, failure_rate=1.0, failure_status=503, retry_after_s=7)

    response = await provider.post("/v1/send", json=EMAIL)

    assert response.status_code == 503
    assert response.headers["Retry-After"] == "7"
    counts = await stats(provider)
    assert counts["failed"] == 1
    assert counts["accepted"] == 0


async def test_calls_over_the_limit_get_429_with_retry_after(
    provider: AsyncClient,
) -> None:
    await set_control(provider, max_per_second=1)

    responses = [await provider.post("/v1/send", json=EMAIL) for _ in range(5)]

    # Five calls take a few milliseconds, so they span at most two seconds:
    # at most two are allowed, whenever the clock ticks over.
    limited = [r for r in responses if r.status_code == 429]
    assert len(limited) >= 3
    assert all(r.headers["Retry-After"] == "1" for r in limited)
    counts = await stats(provider)
    assert counts["rate_limited"] == len(limited)
    assert counts["accepted"] == 5 - len(limited)


async def test_put_control_resets_the_fields_it_leaves_out(
    provider: AsyncClient,
) -> None:
    await set_control(provider, reply_delay_ms=3000, failure_rate=0.5)
    await set_control(provider, reply_delay_ms=100)

    current = (await provider.get("/control")).json()

    assert current["reply_delay_ms"] == 100
    assert current["failure_rate"] == 0.0


async def test_put_control_rejects_an_unknown_field(provider: AsyncClient) -> None:
    response = await provider.put("/control", json={"delay_ms": 100})

    assert response.status_code == 422


async def test_deleting_stats_starts_the_counts_again(provider: AsyncClient) -> None:
    await provider.post("/v1/send", json=EMAIL, headers={"Idempotency-Key": "n1"})

    await provider.delete("/stats")

    counts = await stats(provider)
    assert counts["calls"] == 0
    assert counts["unique"] == 0
