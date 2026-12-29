"""Profiles cached in Redis, cache-aside (docs/design/users-v1.md).

Every function here treats Redis as optional: an error or a timeout is counted
and then ignored, and the caller carries on with Postgres.
"""

import random
import uuid

from prometheus_client import Counter
from redis.asyncio import Redis
from redis.exceptions import RedisError

# How long a cached profile lives. It's the longest one can be out of date, in
# the rare cases where deleting it after an update doesn't happen.
TTL_SECONDS = 300
# Each key's TTL is up to 10% shorter or longer, so profiles cached in the same
# second (as in a load test's warm-up) don't all expire in the same second.
TTL_SPREAD = 0.1

# Exposed as users_profile_cache_total{result="hit|miss|error"}. Hit ratio:
# hits / (hits + misses).
CACHE_RESULTS = Counter(
    "users_profile_cache",
    "Profile cache lookups and writes, by result.",
    labelnames=["result"],
)

# Each result starts at 0. Otherwise a label appears only when it first goes
# up, already at 1, and Prometheus's increase() would miss that first one.
for _result in ("hit", "miss", "error"):
    CACHE_RESULTS.labels(_result)


def _key(user_id: uuid.UUID) -> str:
    # v1 is the version of the stored format, not the release. Change it if
    # ProfileResponse changes shape, and old entries are never read again.
    return f"users:v1:profile:{user_id}"


async def get_profile(redis: Redis, user_id: uuid.UUID) -> bytes | None:
    """The cached profile JSON, or None on a miss or a Redis error."""
    try:
        cached = await redis.get(_key(user_id))
    except RedisError:
        CACHE_RESULTS.labels("error").inc()
        return None
    if cached is None:
        CACHE_RESULTS.labels("miss").inc()
        return None
    CACHE_RESULTS.labels("hit").inc()
    # redis-py's types allow str too, for clients made with decode_responses.
    # Ours isn't (app/cache.py), so this is always bytes.
    return cached if isinstance(cached, bytes) else cached.encode()


async def set_profile(redis: Redis, user_id: uuid.UUID, profile_json: bytes) -> None:
    """Caches profile JSON. A failure only means the next read misses too."""
    ttl = round(TTL_SECONDS * random.uniform(1 - TTL_SPREAD, 1 + TTL_SPREAD))
    try:
        await redis.set(_key(user_id), profile_json, ex=ttl)
    except RedisError:
        CACHE_RESULTS.labels("error").inc()


async def delete_profile(redis: Redis, user_id: uuid.UUID) -> None:
    """Removes a cached profile. If this fails, the TTL ends it instead."""
    try:
        await redis.delete(_key(user_id))
    except RedisError:
        CACHE_RESULTS.labels("error").inc()
