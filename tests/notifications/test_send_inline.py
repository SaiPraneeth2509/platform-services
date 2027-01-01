"""POST /v1/notifications/email with inline sending: the request calls the
provider and waits (docs/design/notifications.md, the "before" state)."""

import asyncio
import logging
from collections.abc import AsyncIterator

import pytest
from httpx import AsyncClient
from structlog.testing import capture_logs

from app.main import app
from app.notifications.provider import EmailProvider, create_email_provider

ANA = {"email": "ana@example.com", "password": "correct horse battery"}
EMAIL = {"to": "bob@example.com", "subject": "Your receipt", "text": "Thanks, Bob"}
URL = "/v1/notifications/email"


@pytest.fixture
async def ana(client: AsyncClient) -> dict[str, str]:
    """Signs Ana up, logs her in, and returns the header that authenticates."""
    await client.post("/v1/users", json={**ANA, "display_name": "Ana"})
    response = await client.post("/v1/auth/login", json=ANA)
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
async def fake(client: AsyncClient, fake_email_url: str) -> AsyncIterator[AsyncClient]:
    """Points the app at the fake provider, and returns a client for the fake's
    /control and /stats. The provider made at startup points at port 1, where
    nothing listens."""
    started_with = app.state.email_provider
    app.state.email_provider = create_email_provider(fake_email_url)
    async with AsyncClient(base_url=fake_email_url) as control:
        yield control
    # Put the startup one back, so the app's shutdown closes it as usual.
    await app.state.email_provider.client.aclose()
    app.state.email_provider = started_with


async def switch_provider(provider: EmailProvider) -> None:
    """Replaces the provider the `fake` fixture set up, with other limits."""
    await app.state.email_provider.client.aclose()
    app.state.email_provider = provider


async def provider_stats(fake: AsyncClient) -> dict[str, int]:
    result: dict[str, int] = (await fake.get("/stats")).json()
    return result


async def test_a_send_returns_200_and_the_provider_gets_it_once(
    client: AsyncClient, ana: dict[str, str], fake: AsyncClient
) -> None:
    response = await client.post(URL, json=EMAIL, headers=ana)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "sent"
    assert len(body["id"]) == 36
    counts = await provider_stats(fake)
    assert counts["calls"] == 1
    assert counts["accepted"] == 1


async def test_without_a_token_nothing_is_sent(
    client: AsyncClient, fake: AsyncClient
) -> None:
    response = await client.post(URL, json=EMAIL)

    assert response.status_code == 401
    assert (await provider_stats(fake))["calls"] == 0


@pytest.mark.parametrize(
    "change",
    [
        {"to": "not an address"},
        {"subject": ""},
        {"subject": "   "},
        {"subject": "Hi\nBcc: everyone@example.com"},
        {"subject": "s" * 201},
        {"text": ""},
        {"text": "t" * 10_001},
        {"bcc": "eve@example.com"},
    ],
)
async def test_an_invalid_email_returns_422_and_nothing_is_sent(
    client: AsyncClient,
    ana: dict[str, str],
    fake: AsyncClient,
    change: dict[str, str],
) -> None:
    response = await client.post(URL, json={**EMAIL, **change}, headers=ana)

    assert response.status_code == 422
    assert (await provider_stats(fake))["calls"] == 0


async def test_a_provider_failure_returns_502_and_is_not_retried(
    client: AsyncClient, ana: dict[str, str], fake: AsyncClient
) -> None:
    await fake.put("/control", json={"failure_rate": 1.0, "failure_status": 503})

    response = await client.post(URL, json=EMAIL, headers=ana)

    assert response.status_code == 502
    # A retry could send the email twice if the provider had sent it. There's
    # no idempotency key yet, so there's no retry.
    assert (await provider_stats(fake))["calls"] == 1


async def test_a_provider_slower_than_the_read_timeout_returns_504(
    client: AsyncClient, ana: dict[str, str], fake: AsyncClient, fake_email_url: str
) -> None:
    await switch_provider(create_email_provider(fake_email_url, read_timeout=0.2))
    await fake.put("/control", json={"reply_delay_ms": 500})

    response = await client.post(URL, json=EMAIL, headers=ana)

    assert response.status_code == 504


async def test_sends_over_the_limit_wait_then_get_503_with_retry_after(
    client: AsyncClient, ana: dict[str, str], fake: AsyncClient, fake_email_url: str
) -> None:
    # 2 sends in flight, each 0.3 s, and 0.45 s to wait for a place. Of 10 sent
    # at once: 2 start at 0 s, 2 more at 0.3 s, and the next places free up at
    # 0.6 s, after the other 6 have given up.
    # httpx's own pool timeout would send all 10: see EmailProvider.
    await switch_provider(
        create_email_provider(fake_email_url, max_in_flight=2, wait_seconds=0.45)
    )
    await fake.put("/control", json={"reply_delay_ms": 300})

    responses = await asyncio.gather(
        *(client.post(URL, json=EMAIL, headers=ana) for _ in range(10))
    )

    statuses = sorted(r.status_code for r in responses)
    assert statuses == [200] * 4 + [503] * 6
    refused = [r for r in responses if r.status_code == 503]
    assert all(r.headers["Retry-After"] == "1" for r in refused)
    # The refused sends never reached the provider.
    assert (await provider_stats(fake))["calls"] == 4


async def test_an_unreachable_provider_returns_502(
    client: AsyncClient, ana: dict[str, str]
) -> None:
    # No fake: the provider made at startup points at port 1.
    response = await client.post(URL, json=EMAIL, headers=ana)

    assert response.status_code == 502


@pytest.mark.parametrize("failure_rate", [0.0, 1.0])
async def test_the_logs_hold_no_address_subject_or_text(
    client: AsyncClient,
    ana: dict[str, str],
    fake: AsyncClient,
    caplog: pytest.LogCaptureFixture,
    failure_rate: float,
) -> None:
    await fake.put("/control", json={"failure_rate": failure_rate})

    with capture_logs() as ours, caplog.at_level(logging.DEBUG):
        await client.post(URL, json=EMAIL, headers=ana)

    # Our own log lines, and every library's (httpx logs each request).
    everything = str(ours) + caplog.text
    assert "email_send" in str(ours)
    for secret in EMAIL.values():
        assert secret not in everything
