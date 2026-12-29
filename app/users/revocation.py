"""The revoked-sessions list: Redis for speed, Postgres as the record.

See docs/design/users-v2.md, "The revocation check".
"""

import time
import uuid

from fastapi import HTTPException, status
from prometheus_client import Counter
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.users.models import LoginSession
from app.users.tokens import LIFETIME

# One sorted set, with no TTL. volatile-lru only evicts keys that have a TTL,
# so this one is never evicted, and a revoked token can't start working again
# because Redis ran short of memory. Member: the session ID. Score: the Unix
# time after which the entry can go.
KEY = "users:v2:revoked_sessions"
# A revoked session's access tokens were all issued before the revocation, so
# they're all expired one LIFETIME later. A minute more allows for clock drift.
KEEP_SECONDS = LIFETIME.total_seconds() + 60

# Exposed as users_revocation_checks_total{result="ok|revoked|fallback"}.
# fallback: Redis failed and Postgres answered.
CHECKS = Counter(
    "users_revocation_checks",
    "Revocation checks on authenticated requests, by result.",
    labelnames=["result"],
)
# Each result starts at 0, so the first fallback is counted as an increase
# (see the same lines in app/users/cache.py).
for _result in ("ok", "revoked", "fallback"):
    CHECKS.labels(_result)


async def record(redis: Redis, session_ids: list[uuid.UUID]) -> None:
    """Puts sessions on the list. Raises RedisError: the caller decides."""
    if not session_ids:
        return
    now = time.time()
    # One round trip. Removing the entries whose time is up keeps the set to
    # the last 15 minutes of revocations, with no cleanup job.
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zadd(KEY, {str(sid): now + KEEP_SECONDS for sid in session_ids})
        pipe.zremrangebyscore(KEY, "-inf", now)
        await pipe.execute()


async def is_revoked(
    redis: Redis, session: AsyncSession, session_id: uuid.UUID
) -> bool:
    """Asks Redis, or Postgres if Redis fails. 503 if both fail."""
    try:
        revoked = await redis.zscore(KEY, str(session_id)) is not None
    except RedisError:
        pass
    else:
        CHECKS.labels("revoked" if revoked else "ok").inc()
        return revoked

    # Not "accept every token" (a logged-out token would work again) and not
    # "reject every request" (Redis could take the API down): Postgres has
    # the answer.
    CHECKS.labels("fallback").inc()
    try:
        result = await session.execute(
            select(LoginSession.revoked_at).where(LoginSession.id == session_id)
        )
        row = result.one_or_none()
    except (SQLAlchemyError, OSError):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="try again later"
        ) from None
    finally:
        # Give the connection back now: the route may wait on Redis next (the
        # profile cache), and a slow Redis would otherwise hold it for 100 ms
        # (the Users v1 lesson, see "Redis down and Redis slow" in docs/baseline.md).
        await session.close()
    # No row: the session's user was deleted, so it's as good as revoked.
    return row is None or row.revoked_at is not None
