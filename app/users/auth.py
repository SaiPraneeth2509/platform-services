"""The dependencies that turn an Authorization header into a caller."""

import uuid
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.cache import RedisDep
from app.config import SettingsDep
from app.db import SessionDep
from app.users import revocation
from app.users.tokens import AccessClaims, read_access_token

# auto_error=False: a missing header gives None here, so the 401 below is used
# for every failure instead of FastAPI's own response.
_bearer = HTTPBearer(auto_error=False)


def unauthorized() -> HTTPException:
    # One response for every failure, so a caller can't tell an expired token
    # from a forged or revoked one. WWW-Authenticate says which scheme to use.
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail="not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def current_caller(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: SettingsDep,
    redis: RedisDep,
    session: SessionDep,
) -> AccessClaims:
    if credentials is None:
        raise unauthorized()
    try:
        claims = read_access_token(credentials.credentials, settings.jwt_secret)
    except jwt.InvalidTokenError:
        raise unauthorized() from None
    # Checked on every request, so a logged-out token fails at once. The
    # database session connects only if Redis fails (app/users/revocation.py).
    if await revocation.is_revoked(redis, session, claims.session_id):
        raise unauthorized()
    return claims


async def current_user_id(
    caller: Annotated[AccessClaims, Depends(current_caller)],
) -> uuid.UUID:
    return caller.user_id


# Routes declare `user_id: CurrentUserId` to require a valid token, or
# `caller: CurrentCaller` when they also need the session (logout). FastAPI runs
# current_caller once per request, even if both are used.
CurrentCaller = Annotated[AccessClaims, Depends(current_caller)]
CurrentUserId = Annotated[uuid.UUID, Depends(current_user_id)]
