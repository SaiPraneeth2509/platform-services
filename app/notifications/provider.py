"""The email provider's HTTP client, with a limit on sends in flight. One per
process, created at startup.

Inline sending: the request waits for the provider. This is the "before" state
that the queue replaces (docs/design/notifications.md, Part 1).
"""

from dataclasses import dataclass
from typing import Annotated

import anyio
import httpx
from fastapi import Depends, Request

# At most this many sends wait on the provider at once. With a provider that
# takes D seconds, that allows about MAX_IN_FLIGHT / D sends per second
# (Little's law): 33/s at 3 s.
MAX_IN_FLIGHT = 100
# How long a send waits for one of those places before giving up with 503.
WAIT_SECONDS = 5.0
# How long the provider may take to reply. Generous, so that a slow provider
# shows up as slow sends rather than failed ones.
READ_TIMEOUT_SECONDS = 10.0


@dataclass
class EmailProvider:
    client: httpx.AsyncClient
    # Our own limit, in front of httpx's. httpx's pool timeout can't be relied
    # on for this: httpcore 1.0.9 hands a freed connection to every waiting
    # request at once, and all but one start waiting again with a fresh
    # timeout. With sends finishing every few milliseconds, nobody ever times
    # out, and the queue grows without limit (measured: waits of 45 s with a
    # 5 s pool timeout).
    in_flight: anyio.CapacityLimiter
    wait_seconds: float


def create_email_provider(
    base_url: str,
    *,
    max_in_flight: int = MAX_IN_FLIGHT,
    wait_seconds: float = WAIT_SECONDS,
    read_timeout: float = READ_TIMEOUT_SECONDS,
) -> EmailProvider:
    """Connects lazily: nothing is opened until the first send."""
    client = httpx.AsyncClient(
        base_url=base_url,
        # One connection per place in flight, and all of them kept open
        # between sends. httpx's default keeps 20, so under load most sends
        # would open a new one (the pool script: 300 sends at once took 3.7 s
        # instead of 3.3 s).
        limits=httpx.Limits(
            max_connections=max_in_flight,
            max_keepalive_connections=max_in_flight,
        ),
        # pool: a send already holds a place, so a connection is always free.
        timeout=httpx.Timeout(connect=1.0, read=read_timeout, write=1.0, pool=1.0),
    )
    return EmailProvider(
        client=client,
        in_flight=anyio.CapacityLimiter(max_in_flight),
        wait_seconds=wait_seconds,
    )


def get_email_provider(request: Request) -> EmailProvider:
    """The provider created at startup (see lifespan in app/main.py)."""
    provider: EmailProvider = request.app.state.email_provider
    return provider


# Routes declare `provider: EmailProviderDep` to get it.
EmailProviderDep = Annotated[EmailProvider, Depends(get_email_provider)]
