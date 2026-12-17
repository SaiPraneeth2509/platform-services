from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def test_each_module_has_its_own_schema_and_history(db: AsyncConnection) -> None:
    result = await db.execute(
        text(
            "SELECT table_schema FROM information_schema.tables "
            "WHERE table_name = 'alembic_version'"
        )
    )

    assert result.scalars().all() == ["users"]
