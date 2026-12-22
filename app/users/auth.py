"""The dependency that turns an Authorization header into a user ID."""

import uuid
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import SettingsDep
from app.users.tokens import read_user_id

# auto_error=False: a missing header gives None here, so the 401 below is used
# for every failure instead of FastAPI's own response.
_bearer = HTTPBearer(auto_error=False)


def _unauthorized() -> HTTPException:
    # One response for every failure, so a caller can't tell an expired token
    # from a forged one. WWW-Authenticate says which scheme to use.
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail="not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def current_user_id(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: SettingsDep,
) -> uuid.UUID:
    if credentials is None:
        raise _unauthorized()
    try:
        return read_user_id(credentials.credentials, settings.jwt_secret)
    except jwt.InvalidTokenError:
        raise _unauthorized() from None


# Routes declare `user_id: CurrentUserId` to require a valid token.
CurrentUserId = Annotated[uuid.UUID, Depends(current_user_id)]
