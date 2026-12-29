"""Access tokens (JWTs signed with HS256) and refresh tokens (random, opaque)."""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from uuid_utils.compat import uuid7

ISSUER = "platform-users"
ALGORITHM = "HS256"
# How long a stolen access token works if nobody logs out. It also sets how
# long a revoked session must stay on the revoked list (app/users/revocation.py).
LIFETIME = timedelta(minutes=15)
# A session ends this long after login. Refreshing doesn't extend it.
SESSION_LIFETIME = timedelta(days=30)


@dataclass(frozen=True)
class AccessClaims:
    """What a valid access token says: who it's for, and which session."""

    user_id: uuid.UUID
    session_id: uuid.UUID


def create_access_token(
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    secret: str,
    now: datetime | None = None,
) -> str:
    # `now` can be set by tests, to make a token that has already expired.
    issued_at = now or datetime.now(UTC)
    claims = {
        "sub": str(user_id),  # who the token is for
        "sid": str(session_id),  # which login: logout revokes this
        "jti": str(uuid7()),  # this token's own ID, for logs and tracing
        "iat": issued_at,  # when it was issued
        "exp": issued_at + LIFETIME,  # when it stops working
        "iss": ISSUER,  # who issued it
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def read_access_token(token: str, secret: str) -> AccessClaims:
    """The claims of a valid token. Raises jwt.InvalidTokenError otherwise."""
    claims = jwt.decode(
        token,
        secret,
        # Pinned: only HS256 is accepted, whatever the token's own header says.
        # This is what rejects "alg": "none" tokens, which have no signature.
        algorithms=[ALGORITHM],
        issuer=ISSUER,
        # Without exp, a token would never expire. Without sid, it couldn't be
        # revoked: tokens from before sessions existed are rejected.
        options={"require": ["exp", "iat", "iss", "sub", "sid", "jti"]},
    )
    try:
        return AccessClaims(
            user_id=uuid.UUID(claims["sub"]), session_id=uuid.UUID(claims["sid"])
        )
    except (ValueError, TypeError):
        raise jwt.InvalidTokenError("sub or sid is not a UUID") from None


def new_refresh_token() -> str:
    # 32 random bytes, 43 URL-safe characters. Unguessable, so unlike a
    # password it needs no slow hash (docs/design/users-v2.md).
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> bytes:
    """The SHA-256 the database stores and looks tokens up by."""
    return hashlib.sha256(token.encode()).digest()
