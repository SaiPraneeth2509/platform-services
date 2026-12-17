"""Entry point: creates the FastAPI app and its operational endpoints."""

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.logging_config import configure_logging
from app.middleware import log_request

configure_logging()

app = FastAPI(title="Platform Services")
app.middleware("http")(log_request)


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness: is the process working? Checks no dependencies on purpose."""
    return {"status": "fine"}


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Current metric values, in the text format Prometheus scrapes."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
