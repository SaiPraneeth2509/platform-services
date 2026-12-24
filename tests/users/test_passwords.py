import threading
import time

import anyio
import pytest

from app.users import passwords


class SlowHasher:
    """Stands in for argon2: takes 50 ms per call and records how many overlap."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = 0
        self.most_at_once = 0

    def _work(self) -> None:
        with self._lock:
            self._running += 1
            self.most_at_once = max(self.most_at_once, self._running)
        time.sleep(0.05)
        with self._lock:
            self._running -= 1

    def verify(self, password_hash: str, password: str) -> bool:
        self._work()
        return True

    def hash(self, password: str) -> str:
        self._work()
        return "hashed"


async def test_only_one_argon2_check_runs_at_a_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hasher = SlowHasher()
    monkeypatch.setattr(passwords, "_hasher", hasher)

    # A burst: 5 logins and 3 sign-ups all arrive at once.
    async with anyio.create_task_group() as tg:
        for _ in range(5):
            tg.start_soon(passwords.verify_password, "hash", "password")
        for _ in range(3):
            tg.start_soon(passwords.hash_password, "password")

    # Each argon2 call allocates 64 MiB, so more than one at a time is what
    # ran the container out of memory.
    assert hasher.most_at_once == 1
