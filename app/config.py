"""Settings read from environment variables, checked once at startup."""

import os
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

# HS256 is only as strong as its key. The design asks for at least 32 random
# bytes, which is 64 characters when written as hex (2 characters per byte).
MIN_JWT_SECRET_LENGTH = 64


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str
    redis_url: str
    rabbitmq_url: str
    email_provider_url: str


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"{name} is not set. Copy .env.example to .env and fill it in."
        )
    return value


def load_settings() -> Settings:
    """Reads and checks every setting, so bad config fails at startup."""
    jwt_secret = _require("JWT_SECRET")
    if len(jwt_secret) < MIN_JWT_SECRET_LENGTH:
        raise RuntimeError(
            f"JWT_SECRET must be at least {MIN_JWT_SECRET_LENGTH} characters "
            "(32 random bytes as hex). "
            "Generate one with: openssl rand -hex 32"
        )
    return Settings(
        database_url=_require("DATABASE_URL"),
        jwt_secret=jwt_secret,
        redis_url=_require("REDIS_URL"),
        rabbitmq_url=_require("RABBITMQ_URL"),
        email_provider_url=_require("EMAIL_PROVIDER_URL"),
    )


def get_settings(request: Request) -> Settings:
    """The settings loaded at startup (see lifespan in app/main.py)."""
    settings: Settings = request.app.state.settings
    return settings


# Routes and dependencies declare `settings: SettingsDep` to read them.
SettingsDep = Annotated[Settings, Depends(get_settings)]
