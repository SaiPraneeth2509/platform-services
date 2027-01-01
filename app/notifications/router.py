"""HTTP endpoints for the notifications module.

Inline sending: each request calls the provider and waits for its reply. This
is the "before" state that the queue replaces (docs/design/notifications.md).
"""

import time

import anyio
import httpx
import structlog
from fastapi import APIRouter, HTTPException, status
from uuid_utils.compat import uuid7

from app.notifications.provider import EmailProvider, EmailProviderDep
from app.notifications.schemas import SendEmailRequest, SendEmailResponse
from app.users.auth import CurrentUserId

router = APIRouter(prefix="/v1", tags=["notifications"])
logger: structlog.stdlib.BoundLogger = structlog.get_logger()


@router.post("/notifications/email")
async def send_email(
    email: SendEmailRequest, sender: CurrentUserId, provider: EmailProviderDep
) -> SendEmailResponse:
    # Made before the call, so a failure can be traced in the logs by its ID.
    # Later it's the idempotency key.
    notification_id = uuid7()
    started = time.perf_counter()
    result, provider_status = await _send(provider, email)

    # Never the address, subject or text: they're personal data.
    logger.info(
        "email_send",
        notification_id=str(notification_id),
        sender=str(sender),
        result=result,
        provider_status=provider_status,
        elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
    )

    if result == "busy":
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="too many emails in flight, try again",
            headers={"Retry-After": "1"},
        )
    if result == "timeout":
        raise HTTPException(
            status.HTTP_504_GATEWAY_TIMEOUT, detail="email provider timed out"
        )
    if result == "provider_error":
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="email provider failed")
    return SendEmailResponse(id=notification_id, status="sent")


async def _send(
    provider: EmailProvider, email: SendEmailRequest
) -> tuple[str, int | None]:
    """Calls the provider. Returns the result and the provider's status code."""
    try:
        with anyio.fail_after(provider.wait_seconds):
            await provider.in_flight.acquire()
    except TimeoutError:
        # Too many sends already in flight. This one never left, so it's safe
        # to retry.
        return "busy", None
    try:
        response = await provider.client.post(
            "/v1/send",
            json={"to": email.to, "subject": email.subject, "text": email.text},
        )
    except httpx.TimeoutException:
        # The provider may or may not have sent it.
        return "timeout", None
    except httpx.TransportError:
        # Refused, reset, or unreachable.
        return "provider_error", None
    finally:
        provider.in_flight.release()
    if not response.is_success:
        return "provider_error", response.status_code
    return "sent", response.status_code
