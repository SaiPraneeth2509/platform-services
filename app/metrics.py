"""Prometheus metrics for HTTP requests."""

from fastapi import Request
from prometheus_client import Histogram

# One histogram covers three of our numbers: request rate (how many it counted),
# error rate (its status label) and latency percentiles (its buckets).
#
# A bucket counts requests that took up to that many seconds. Percentiles are
# estimated from the buckets, so they need to be close together where requests
# usually land. The library's defaults start at 5 ms, too coarse for this app.
REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "Time to handle an HTTP request, in seconds.",
    labelnames=["method", "route", "status"],
    buckets=(
        0.0005,
        0.001,
        0.0025,
        0.005,
        0.01,
        0.025,
        0.05,
        0.1,
        0.25,
        0.5,
        1,
        2.5,
        5,
        10,
    ),
)


def observe_request(request: Request, status: int, seconds: float) -> None:
    """Record one finished request."""
    # Use the route's pattern (/users/{user_id}), never the real path (/users/42).
    # Every distinct value becomes a new time series that Prometheus must store.
    route = getattr(request.scope.get("route"), "path", "unmatched")
    if route == "/metrics":
        return  # Prometheus's own scrapes are not user traffic.
    REQUEST_DURATION.labels(request.method, route, str(status)).observe(seconds)
