import asyncio

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool


async def test_each_module_has_its_own_schema_and_history(db: AsyncConnection) -> None:
    result = await db.execute(
        text(
            "SELECT table_schema FROM information_schema.tables "
            "WHERE table_name = 'alembic_version'"
        )
    )

    assert result.scalars().all() == ["users"]


def users_table_exists(database_url: str) -> bool:
    async def query() -> bool:
        engine = create_async_engine(database_url, poolclass=NullPool)
        async with engine.connect() as connection:
            # to_regclass returns NULL when the table doesn't exist.
            result = await connection.execute(
                text("SELECT to_regclass('users.users') IS NOT NULL")
            )
            exists = bool(result.scalar_one())
        await engine.dispose()
        return exists

    return asyncio.run(query())


# A plain (not async) test, because Alembic's env.py calls asyncio.run() itself,
# and that can't run inside an event loop pytest has already started.
def test_users_migrations_downgrade_and_upgrade_again(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config("alembic.ini", ini_section="users")

    try:
        command.downgrade(config, "base")
        assert not users_table_exists(database_url)

        command.upgrade(config, "head")
        assert users_table_exists(database_url)
    finally:
        # Leave the shared test database migrated, even if an assert failed.
        command.upgrade(config, "head")


async def test_the_database_rejects_an_uppercase_email(db: AsyncConnection) -> None:
    with pytest.raises(IntegrityError, match="users_email_lowercase"):
        await db.execute(
            text(
                "INSERT INTO users.users (id, email, password_hash, display_name) "
                "VALUES (gen_random_uuid(), 'Ana@x.com', 'not-a-real-hash', 'Ana')"
            )
        )
