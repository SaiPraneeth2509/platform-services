"""Password hashing with argon2, kept off the event loop."""

from anyio import to_thread
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

# argon2-cffi's defaults: time_cost 3, 64 MiB, parallelism 4. About 61 ms of CPU
# on one core (see docs/design/users-v0.md).
_hasher = PasswordHasher()


async def hash_password(password: str) -> str:
    # Hashing is slow CPU work. Run directly in an async route, it would stop
    # every other request for ~61 ms. A worker thread lets them carry on.
    return await to_thread.run_sync(_hasher.hash, password)


# Checked against when the email has no account, so an unknown email costs the
# same argon2 check as a wrong password. Without it, a fast 401 would reveal
# that the email isn't registered. Made once, when this module is first imported.
DUMMY_HASH = _hasher.hash("not a real password: only used to keep timing equal")


async def verify_password(password_hash: str, password: str) -> bool:
    """True if the password matches. Slow on purpose, so also run in a thread."""
    try:
        return await to_thread.run_sync(_hasher.verify, password_hash, password)
    except VerifyMismatchError:
        return False


def needs_rehash(password_hash: str) -> bool:
    """True if the hash was made with older settings than the current ones.

    Cheap: it only reads the settings written at the start of the hash.
    """
    return _hasher.check_needs_rehash(password_hash)
