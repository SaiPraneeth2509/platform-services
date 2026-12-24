"""Creates the 1,000 users the Users load tests log in as.

Usage: uv run --env-file .env python loadtests/users_seed.py

Safe to run again: existing users are left as they are. Inserts straight into
the database, because 1,000 sign-ups through the API would hash 1,000
passwords, a few minutes of CPU time.
"""

import asyncio
import os

from argon2 import PasswordHasher
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from uuid_utils.compat import uuid7

USERS = 1_000
# Must match loadtests/lib/users.js.
PASSWORD = "load test password"


def email(n: int) -> str:
    return f"loadtest-{n:04d}@example.com"


async def main() -> None:
    # The same settings as the app (argon2-cffi's defaults), so a login costs
    # exactly what a real one does. One hash serves every user: verifying it
    # costs the same whatever the salt is.
    password_hash = PasswordHasher().hash(PASSWORD)
    rows = [
        {
            "id": uuid7(),
            "email": email(n),
            "password_hash": password_hash,
            "display_name": f"Load test {n}",
        }
        for n in range(1, USERS + 1)
    ]

    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO users.users (id, email, password_hash, display_name)"
                " VALUES (:id, :email, :password_hash, :display_name)"
                " ON CONFLICT (email) DO NOTHING"
            ),
            rows,
        )
        total = await conn.scalar(
            text("SELECT count(*) FROM users.users WHERE email LIKE 'loadtest-%'")
        )
    await engine.dispose()
    # A script's output is for the person running it, not the JSON logs.
    print(f"load test users: {total}")  # noqa: T201


asyncio.run(main())
