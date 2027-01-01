"""A fake email provider, for tests and load runs. Never deployed.

`POST /v1/send` waits, accepts the email (counts it as sent), waits again,
then replies. The two waits are what the lost-and-duplicate runs need:

- A caller killed during the first wait never gets its email accepted. Under
  Celery's defaults the job is already gone from the queue, so it's lost.
- A caller killed during the second wait has had its email accepted, but never
  heard back. If its job runs again, the email is sent twice.

`PUT /control` sets the delays and failures while it runs, and `GET /stats`
returns what it counted. See docs/design/notifications.md, "The fake provider".
"""

import asyncio
import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field


class Control(BaseModel):
    """How the provider behaves. A PUT replaces all of it: fields left out go
    back to these defaults, so each test states exactly what it wants."""

    model_config = ConfigDict(extra="forbid")

    accept_delay_ms: int = Field(default=0, ge=0, le=60_000)
    reply_delay_ms: int = Field(default=0, ge=0, le=60_000)
    # The share of calls answered with failure_status instead of a send.
    failure_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    failure_status: int = Field(default=503, ge=400, le=599)
    # Sent as Retry-After on failures and 429s. None sends no header on
    # failures, and 1 on 429s.
    retry_after_s: int | None = Field(default=None, ge=0, le=3600)
    # Calls allowed in one second; the rest get 429. None means no limit.
    max_per_second: int | None = Field(default=None, ge=1)
    # Answer a repeated Idempotency-Key with the first send's ID, without
    # sending again. Keys are counted either way.
    honour_keys: bool = False


class Email(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to: str
    subject: str
    text: str


@dataclass
class Stats:
    calls: int = 0  # Every POST /v1/send that arrived.
    accepted: int = 0  # Emails sent, repeats included.
    no_key: int = 0  # Of those, sent without an Idempotency-Key.
    suppressed: int = 0  # Repeats not sent again, because honour_keys was on.
    failed: int = 0  # Answered with failure_status on purpose.
    rate_limited: int = 0  # Answered 429, over max_per_second.
    abandoned: int = 0  # The caller left during the first wait: not sent.
    max_calls_per_second: int = 0  # The most calls that arrived in one second.
    # The first send's ID for each key, so a repeat can be answered with it.
    ids: dict[str, str] = field(default_factory=dict)
    # Calls in the current wall-clock second, for the limit and the maximum.
    second: int = 0
    calls_this_second: int = 0

    def as_json(self) -> dict[str, int]:
        unique = len(self.ids) + self.no_key
        return {
            "calls": self.calls,
            "accepted": self.accepted,
            "unique": unique,
            "duplicates": self.accepted - unique,
            "suppressed": self.suppressed,
            "failed": self.failed,
            "rate_limited": self.rate_limited,
            "abandoned": self.abandoned,
            "max_calls_per_second": self.max_calls_per_second,
        }


# One process, one event loop: no two requests change these at the same time.
control = Control()
stats = Stats()

app = FastAPI(title="Fake email provider")


@app.post("/v1/send")
async def send(
    email: Email,
    request: Request,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> Response:
    # Read the settings once, so a PUT during the waits doesn't mix two of them.
    now = control
    stats.calls += 1

    second = int(time.time())
    if second != stats.second:
        stats.second, stats.calls_this_second = second, 0
    stats.calls_this_second += 1
    stats.max_calls_per_second = max(
        stats.max_calls_per_second, stats.calls_this_second
    )

    if now.max_per_second is not None and stats.calls_this_second > now.max_per_second:
        stats.rate_limited += 1
        retry_after = now.retry_after_s if now.retry_after_s is not None else 1
        return JSONResponse(
            {"detail": "rate limited"},
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )

    if random.random() < now.failure_rate:
        stats.failed += 1
        headers = {}
        if now.retry_after_s is not None:
            headers["Retry-After"] = str(now.retry_after_s)
        return JSONResponse(
            {"detail": "failed on purpose"},
            status_code=now.failure_status,
            headers=headers,
        )

    await asyncio.sleep(now.accept_delay_ms / 1000)
    if await request.is_disconnected():
        # Nobody is waiting for the answer, so the email isn't sent.
        stats.abandoned += 1
        return Response(status_code=499)

    # Accept: from here on the email counts as sent.
    if idempotency_key is None:
        stats.accepted += 1
        stats.no_key += 1
        message_id = uuid.uuid4().hex
    elif idempotency_key in stats.ids and now.honour_keys:
        stats.suppressed += 1
        message_id = stats.ids[idempotency_key]
    else:
        stats.accepted += 1
        message_id = stats.ids.setdefault(idempotency_key, uuid.uuid4().hex)

    await asyncio.sleep(now.reply_delay_ms / 1000)
    return JSONResponse({"id": message_id})


@app.get("/control")
async def get_control() -> Control:
    return control


@app.put("/control")
async def put_control(new: Control) -> Control:
    global control
    control = new
    return control


@app.get("/stats")
async def get_stats() -> dict[str, int]:
    return stats.as_json()


@app.delete("/stats", status_code=204)
async def reset_stats() -> None:
    """Starts the counts again, between runs. The control settings stay."""
    global stats
    stats = Stats()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
