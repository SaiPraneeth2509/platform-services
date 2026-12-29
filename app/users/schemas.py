"""Request and response bodies, with the validation rules from the design doc."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
)


def _trim(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _lowercase(email: str) -> str:
    # EmailStr lowercases only the domain. The design treats Ana@x.com and
    # ana@x.com as the same user, so lowercase all of it.
    return email.lower()


# Trimmed, then checked as an email (which also limits it to 254 characters),
# then lowercased.
Email = Annotated[EmailStr, BeforeValidator(_trim), AfterValidator(_lowercase)]

# Any characters, spaces included, and never trimmed: a space is part of the
# password. The upper limit caps request size and hashing work.
Password = Annotated[str, Field(min_length=12, max_length=128)]

DisplayName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]


class SignUpRequest(BaseModel):
    # Unknown fields are an error, so a typo or an "is_admin" is never ignored.
    model_config = ConfigDict(extra="forbid")

    email: Email
    password: Password
    display_name: DisplayName


class SignUpResponse(BaseModel):
    # Lets FastAPI build this from a User row's attributes. No password field
    # exists here, so the hash can never be returned.
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    created_at: datetime


class ProfileResponse(SignUpResponse):
    # Everything sign-up returns, plus when the profile last changed.
    updated_at: datetime


class UpdateProfileRequest(BaseModel):
    # extra="forbid" turns {"email": ...} into a 422 instead of silently
    # ignoring it, so a client can't believe it changed the email.
    model_config = ConfigDict(extra="forbid")

    # Required: the only field that can change, so an empty body is an error.
    display_name: DisplayName


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Email
    # Only an upper limit, which caps hashing work. No minimum: if sign-up's
    # rules change later, older accounts must still be able to log in.
    password: Annotated[str, Field(max_length=128)]


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int  # seconds, for the access token
    # Swapped at POST /v1/auth/refresh for a new pair. Each works only once.
    refresh_token: str


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Ours are 43 characters. The limit only stops oversized input early.
    refresh_token: Annotated[str, Field(min_length=1, max_length=128)]
