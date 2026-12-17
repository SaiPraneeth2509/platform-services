from collections.abc import Iterator

import pytest
from fastapi import APIRouter
from httpx import AsyncClient
from prometheus_client import REGISTRY

from app.main import app


def count(route: str, status: str) -> float:
    """How many GET requests have been recorded for this route and status."""
    labels = {"method": "GET", "route": route, "status": status}
    return REGISTRY.get_sample_value("http_request_duration_seconds_count", labels) or 0


@pytest.fixture
def test_routes() -> Iterator[None]:
    """Adds routes that only these tests need, then removes them."""
    router = APIRouter()

    @router.get("/items/{item_id}")
    async def read_item(item_id: int) -> int:
        return item_id

    @router.get("/crash")
    async def crash() -> None:
        raise RuntimeError("on purpose")

    original = list(app.router.routes)
    app.include_router(router)
    yield
    app.router.routes[:] = original


async def test_counts_a_request(client: AsyncClient) -> None:
    before = count("/health", "200")

    await client.get("/health")

    assert count("/health", "200") == before + 1


@pytest.mark.usefixtures("test_routes")
async def test_groups_requests_by_route_pattern(client: AsyncClient) -> None:
    before = count("/items/{item_id}", "200")

    await client.get("/items/1")
    await client.get("/items/2")

    assert count("/items/{item_id}", "200") == before + 2


@pytest.mark.usefixtures("test_routes")
async def test_counts_a_crash_as_500(client: AsyncClient) -> None:
    before = count("/crash", "500")

    response = await client.get("/crash")

    assert response.status_code == 500
    assert count("/crash", "500") == before + 1


async def test_groups_unknown_paths_together(client: AsyncClient) -> None:
    before = count("unmatched", "404")

    await client.get("/no-such-page")
    await client.get("/another-one")

    assert count("unmatched", "404") == before + 2


async def test_ignores_prometheus_scrapes(client: AsyncClient) -> None:
    await client.get("/metrics")

    assert count("/metrics", "200") == 0
