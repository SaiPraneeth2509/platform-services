"""Creating and checking access tokens (JWTs signed with HS256)."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt

ISSUER = "platform-users"
ALGORITHM = "HS256"
LIFETIME = timedelta(minutes=60)


def create_access_token(
    user_id: uuid.UUID, secret: str, now: datetime | None = None
) -> str:
    # `now` can be set by tests, to make a token that has already expired.
    issued_at = now or datetime.now(UTC)
    claims = {
        "sub": str(user_id),  # who the token is for
        "iat": issued_at,  # when it was issued
        "exp": issued_at + LIFETIME,  # when it stops working
        "iss": ISSUER,  # who issued it
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def read_user_id(token: str, secret: str) -> uuid.UUID:
    """The user ID in a valid token. Raises jwt.InvalidTokenError otherwise."""
    claims = jwt.decode(
        token,
        secret,
        # Pinned: only HS256 is accepted, whatever the token's own header says.
        # This is what rejects "alg": "none" tokens, which have no signature.
        algorithms=[ALGORITHM],
        issuer=ISSUER,
        # Without this, a token with no exp would never expire.
        options={"require": ["exp", "iat", "iss", "sub"]},
    )
    try:
        return uuid.UUID(claims["sub"])
    except ValueError:
        raise jwt.InvalidTokenError("sub is not a user ID") from None
