"""Runs migrations for one module's schema, chosen with `alembic -n <module>`."""

import asyncio
import logging
import os

from alembic import context
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema

# The login from infra/docker-compose.yml, for local development only.
LOCAL_DATABASE_URL = (
    "postgresql+asyncpg://platform:platform_dev@localhost:5432/platform"
)

# Show which migrations run. Does nothing if logging is already set up, as in tests.
logging.basicConfig(level=logging.INFO, format="%(message)s")

schema = context.config.config_ini_section


def run_migrations(connection: Connection) -> None:
    # The schema must exist first, because Alembic's version table lives in it.
    connection.execute(CreateSchema(schema, if_not_exists=True))
    connection.commit()

    # One version table per schema, so each module's history is independent.
    context.configure(connection=connection, version_table_schema=schema)
    with context.begin_transaction():
        context.run_migrations()


async def main() -> None:
    url = os.environ.get("DATABASE_URL", LOCAL_DATABASE_URL)
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline mode (--sql) is not supported. Use a running database.")

asyncio.run(main())
