"""Request and response bodies, with the rules from docs/design/notifications.md."""

import uuid
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    StringConstraints,
)


def _trim(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _one_line(subject: str) -> str:
    # A line break in a subject is how header injection starts: the text after
    # it would be read as a new header, such as a second "To:".
    if "\r" in subject or "\n" in subject:
        raise ValueError("the subject must be one line")
    return subject


# Trimmed, then checked as an address (which also limits it to 254 characters).
# Not lowercased: only the domain is case-insensitive, and the provider is
# given exactly what the caller sent.
Recipient = Annotated[EmailStr, BeforeValidator(_trim)]

Subject = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_one_line),
]

# Plain text, never trimmed: leading spaces can be part of the layout.
Text = Annotated[str, StringConstraints(min_length=1, max_length=10_000)]


class SendEmailRequest(BaseModel):
    # Unknown fields are an error, as in Users: a typo such as "bcc" is never
    # silently ignored.
    model_config = ConfigDict(extra="forbid")

    to: Recipient
    subject: Subject
    text: Text


class SendEmailResponse(BaseModel):
    id: uuid.UUID
    # "sent" while the API calls the provider itself. With the queue it becomes
    # "queued", so callers should read this field rather than the status code.
    status: Literal["sent"]
