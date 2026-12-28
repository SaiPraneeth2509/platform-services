"""The Redis client: one per process, created at startup like the database engine."""

from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff

# Redis answers in well under 1 ms. Waiting longer than this means something is
# wrong, and callers fall back to Postgres instead of waiting (see
# docs/design/users-v1.md).
TIMEOUT_SECONDS = 0.1


def create_redis(redis_url: str) -> Redis:
    """Connects lazily: nothing is sent until the first command."""
    return Redis.from_url(
        redis_url,
        socket_connect_timeout=TIMEOUT_SECONDS,
        socket_timeout=TIMEOUT_SECONDS,
        # redis-py retries a failed command 10 times by default, with growing
        # pauses in between, which would turn a 100 ms timeout into seconds.
        # Fail at once instead: the caller has Postgres to fall back on.
        retry=Retry(NoBackoff(), retries=0),
    )


def get_redis(request: Request) -> Redis:
    """The client created at startup (see lifespan in app/main.py)."""
    redis: Redis = request.app.state.redis
    return redis


# Routes declare `redis: RedisDep` to get the client.
RedisDep = Annotated[Redis, Depends(get_redis)]
