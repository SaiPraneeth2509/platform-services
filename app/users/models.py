"""The users table as Python classes, for reading and writing rows.

The migration in migrations/users/ creates the table. This file only describes
it, so the two must agree.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, MetaData, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    # Every table in this module lives in the users schema.
    metadata = MetaData(schema="users")


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    email: Mapped[str]
    password_hash: Mapped[str]
    display_name: Mapped[str]
    # server_default: Postgres fills these in, and SQLAlchemy reads them back
    # with RETURNING in the same INSERT, so no second query is needed.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
