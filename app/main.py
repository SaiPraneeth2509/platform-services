"""Entry point: creates the FastAPI app and its operational endpoints."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.cache import create_redis
from app.config import load_settings
from app.db import create_engine, create_sessionmaker
from app.logging_config import configure_logging
from app.middleware import log_request
from app.notifications.provider import create_email_provider
from app.notifications.router import router as notifications_router
from app.users.router import router as users_router

configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Runs once at startup (before the yield) and once at shutdown (after it)."""
    settings = load_settings()
    engine = create_engine(settings.database_url)
    app.state.settings = settings
    app.state.sessionmaker = create_sessionmaker(engine)
    app.state.redis = create_redis(settings.redis_url)
    app.state.email_provider = create_email_provider(settings.email_provider_url)
    yield
    # Close the pooled connections cleanly, so Postgres, Redis and the email
    # provider aren't left with dead ones.
    await engine.dispose()
    await app.state.redis.aclose()
    await app.state.email_provider.client.aclose()


app = FastAPI(title="Platform Services", lifespan=lifespan)
app.middleware("http")(log_request)
app.include_router(users_router)
app.include_router(notifications_router)


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness: is the process working? Checks no dependencies on purpose."""
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Current metric values, in the text format Prometheus scrapes."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
