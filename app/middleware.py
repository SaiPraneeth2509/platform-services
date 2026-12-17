"""Middleware that gives each request an ID, then logs and measures it."""

import time
import uuid

import structlog
from fastapi import Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from app.metrics import observe_request

REQUEST_ID_HEADER = "X-Request-ID"

logger: structlog.stdlib.BoundLogger = structlog.get_logger()


def resolve_request_id(header: str | None) -> str:
    """Reuse the caller's ID if it is a valid UUID; otherwise create one."""
    if header is not None:
        try:
            return str(uuid.UUID(header))
        except ValueError:
            pass  # Never log the bad value: a client controls what is in it.
    return str(uuid.uuid4())


async def log_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Attach a request ID to every log line, then log and measure the request."""
    request_id = resolve_request_id(request.headers.get(REQUEST_ID_HEADER))
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)

    status = 500  # Stays 500 if the endpoint raises instead of returning.
    start = time.perf_counter()
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers[REQUEST_ID_HEADER] = request_id
        return response
    finally:
        seconds = time.perf_counter() - start
        observe_request(request, status, seconds)
        # Runs on success and on failure. An exception still continues upward,
        # where Uvicorn logs its traceback with the same request ID.
        logger.info(
            "request_finished",
            method=request.method,
            path=request.url.path,
            status=status,
            duration_ms=round(seconds * 1000, 2),
        )
