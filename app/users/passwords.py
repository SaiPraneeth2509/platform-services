"""Password hashing with argon2, kept off the event loop."""

from anyio import to_thread
from argon2 import PasswordHasher

# argon2-cffi's defaults: time_cost 3, 64 MiB, parallelism 4. About 61 ms of CPU
# on one core (see docs/design/users-v0.md).
_hasher = PasswordHasher()


async def hash_password(password: str) -> str:
    # Hashing is slow CPU work. Run directly in an async route, it would stop
    # every other request for ~61 ms. A worker thread lets them carry on.
    return await to_thread.run_sync(_hasher.hash, password)
