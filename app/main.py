"""Entry point: creates the FastAPI app and its operational endpoints."""

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

app = FastAPI(title="Platform Services")


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness: is the process working? Checks no dependencies on purpose."""
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Current metric values, in the text format Prometheus scrapes."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
