"""HTTP endpoints for the users module."""

import uuid
from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, HTTPException, Response, status
from prometheus_client import Counter
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from uuid_utils.compat import uuid7

from app.cache import RedisDep
from app.config import SettingsDep
from app.db import SessionDep
from app.users import cache, revocation
from app.users.auth import CurrentCaller, CurrentUserId, unauthorized
from app.users.models import LoginSession, RefreshToken, User
from app.users.passwords import (
    DUMMY_HASH,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.users.schemas import (
    LoginRequest,
    ProfileResponse,
    RefreshRequest,
    SignUpRequest,
    SignUpResponse,
    TokenResponse,
    UpdateProfileRequest,
)
from app.users.tokens import (
    LIFETIME,
    SESSION_LIFETIME,
    create_access_token,
    hash_refresh_token,
    new_refresh_token,
)

router = APIRouter(prefix="/v1", tags=["users"])
logger: structlog.stdlib.BoundLogger = structlog.get_logger()

# Exposed as users_refreshes_total{result="rotated|reuse|invalid"}. Any reuse
# means a refresh token was probably stolen (docs/design/users-v2.md).
REFRESHES = Counter(
    "users_refreshes",
    "Refresh-token swaps, by result.",
    labelnames=["result"],
)
# Each result starts at 0, so the first reuse fires the alert (see the same
# lines in app/users/cache.py).
for _result in ("rotated", "reuse", "invalid"):
    REFRESHES.labels(_result)

# Postgres's error code for a unique-constraint violation.
UNIQUE_VIOLATION = "23505"


def _is_duplicate_email(error: IntegrityError) -> bool:
    # error.orig is the database driver's error. Check the code and the
    # constraint name, so only "email already taken" becomes a 409.
    sqlstate = getattr(error.orig, "sqlstate", None)
    return sqlstate == UNIQUE_VIOLATION and "users_email_key" in str(error.orig)


@router.post(
    "/users",
    status_code=status.HTTP_201_CREATED,
    response_model=SignUpResponse,
    responses={status.HTTP_409_CONFLICT: {"description": "Email already registered"}},
)
async def sign_up(body: SignUpRequest, session: SessionDep, response: Response) -> User:
    user = User(
        # Time-ordered, so new rows go at the end of the primary-key index.
        id=uuid7(),
        email=body.email,
        password_hash=await hash_password(body.password),
        display_name=body.display_name,
    )
    session.add(user)
    # No "does this email exist?" check first: two sign-ups at the same moment
    # could both pass it. The unique constraint decides, and we report its answer.
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        if _is_duplicate_email(error):
            raise HTTPException(
                status.HTTP_409_CONFLICT, detail="email already registered"
            ) from None
        raise

    response.headers["Location"] = "/v1/users/me"
    return user


@router.post(
    "/auth/login",
    response_model=TokenResponse,
    responses={
        status.HTTP_401_UNAUTHORIZED: {"description": "Wrong email or password"}
    },
)
async def log_in(
    body: LoginRequest, session: SessionDep, settings: SettingsDep
) -> TokenResponse:
    user = await session.scalar(select(User).where(User.email == body.email))

    # Always run one argon2 check, even for an unknown email, so both failures
    # take the same time and get the same response.
    password_hash = user.password_hash if user else DUMMY_HASH
    password_ok = await verify_password(password_hash, body.password)
    if user is None or not password_ok:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

        # The only moment the plain password is available, so the only chance to
    # upgrade a hash made with older settings.
    if needs_rehash(user.password_hash):
        user.password_hash = await hash_password(body.password)

    # A new session for this device, with its first refresh token.
    login = LoginSession(
        id=uuid7(),
        user_id=user.id,
        expires_at=datetime.now(UTC) + SESSION_LIFETIME,
    )
    session.add(login)
    # The session row must exist before the token that points to it.
    await session.flush()
    refresh_token = new_refresh_token()
    session.add(
        RefreshToken(token_hash=hash_refresh_token(refresh_token), session_id=login.id)
    )
    await session.commit()

    return _token_pair(user.id, login.id, refresh_token, settings.jwt_secret)


def _token_pair(
    user_id: uuid.UUID, session_id: uuid.UUID, refresh_token: str, secret: str
) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(user_id, session_id, secret),
        expires_in=int(LIFETIME.total_seconds()),
        refresh_token=refresh_token,
    )


@router.post(
    "/auth/refresh",
    response_model=TokenResponse,
    responses={status.HTTP_401_UNAUTHORIZED: {"description": "Token not usable"}},
)
async def refresh(
    body: RefreshRequest, session: SessionDep, settings: SettingsDep, redis: RedisDep
) -> TokenResponse:
    # FOR UPDATE locks the token and its session until the commit, so two
    # refreshes with the same token take turns: the second sees it replaced.
    result = await session.execute(
        select(RefreshToken, LoginSession)
        .join(LoginSession, RefreshToken.session_id == LoginSession.id)
        .where(RefreshToken.token_hash == hash_refresh_token(body.refresh_token))
        .with_for_update()
    )
    row = result.one_or_none()
    # Every failure is the same 401, so a thief can't tell whether reuse was
    # spotted.
    if row is None:
        REFRESHES.labels("invalid").inc()
        raise unauthorized()
    token, login = row
    if login.revoked_at is not None or login.expires_at <= datetime.now(UTC):
        REFRESHES.labels("invalid").inc()
        raise unauthorized()

    if token.replaced_at is not None:
        # Reuse: this token was already swapped. Either a thief or the user
        # holds a stolen copy, and the server can't tell which, so the session
        # ends for both.
        await _revoke_sessions(session, [login.id], "reuse")
        await session.commit()
        REFRESHES.labels("reuse").inc()
        logger.warning(
            "refresh_token_reused", session_id=str(login.id), user_id=str(login.user_id)
        )
        try:
            await revocation.record(redis, [login.id])
        except RedisError:
            # The refresh token is dead (Postgres). The session's access
            # tokens work until they expire, at most 15 minutes. Logged, so
            # it's visible.
            logger.error("reuse_not_recorded_in_redis", session_id=str(login.id))
        raise unauthorized()

    # Rotation: retire this token, then issue the next one. In this order,
    # because only one current token per session is allowed.
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == token.token_hash)
        .values(replaced_at=func.now())
    )
    new_token = new_refresh_token()
    session.add(
        RefreshToken(token_hash=hash_refresh_token(new_token), session_id=login.id)
    )
    await session.commit()
    REFRESHES.labels("rotated").inc()
    return _token_pair(login.user_id, login.id, new_token, settings.jwt_secret)


async def _revoke_sessions(
    session: AsyncSession, session_ids: list[uuid.UUID], reason: str
) -> None:
    # COALESCE keeps the first revocation's time and reason, so revoking again
    # changes nothing. That makes a retry after a 503 safe.
    await session.execute(
        update(LoginSession)
        .where(LoginSession.id.in_(session_ids))
        .values(
            revoked_at=func.coalesce(LoginSession.revoked_at, func.now()),
            revoked_reason=func.coalesce(LoginSession.revoked_reason, reason),
        )
    )


async def _record_or_503(redis: Redis, session_ids: list[uuid.UUID]) -> None:
    # Postgres has the revocation already, so the refresh token is dead. If
    # Redis didn't take it, the access token would still work: say so with a
    # 503 instead of pretending, and let the client retry.
    try:
        await revocation.record(redis, session_ids)
    except RedisError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="logout incomplete, retry"
        ) from None


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def log_out(caller: CurrentCaller, session: SessionDep, redis: RedisDep) -> None:
    """Ends this device's session: its access token fails from the next request."""
    await _revoke_sessions(session, [caller.session_id], "logout")
    await session.commit()
    await _record_or_503(redis, [caller.session_id])


@router.post("/auth/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def log_out_everywhere(
    caller: CurrentCaller, session: SessionDep, redis: RedisDep
) -> None:
    """Ends every session of this user, on every device."""
    # Sessions past expires_at can't be refreshed, and their access tokens
    # expired long ago, so they're left alone.
    result = await session.execute(
        select(LoginSession.id).where(
            LoginSession.user_id == caller.user_id,
            LoginSession.expires_at > func.now(),
        )
    )
    session_ids = list(result.scalars())
    await _revoke_sessions(session, session_ids, "logout_all")
    await session.commit()
    await _record_or_503(redis, session_ids)


@router.get("/users/me", response_model=ProfileResponse)
async def get_profile(
    user_id: CurrentUserId, session: SessionDep, redis: RedisDep
) -> Response:
    # Cache-aside: Redis first, Postgres on a miss (docs/design/users-v1.md).
    cached = await cache.get_profile(redis, user_id)
    if cached is not None:
        # Stored below from ProfileResponse, so it's already the right JSON.
        # Sending the bytes as they are, without building the model again, is
        # most of what a hit saves.
        return Response(cached, media_type="application/json")

    # Looks up by primary key, the cheapest query there is.
    user = await session.get(User, user_id)
    if user is None:
        # A valid token for a user that no longer exists: treated like a bad
        # token, since the caller can't be authenticated as anyone. Nothing is
        # cached, so a user created later isn't hidden behind a cached "no".
        raise unauthorized()
    profile_json = ProfileResponse.model_validate(user).model_dump_json().encode()
    # Give the database connection back before the cache write. If Redis is
    # slow, the write waits up to its timeout, and holding a connection that
    # long lets the pool's 15 connections serve only about 150 misses/s.
    await session.close()
    await cache.set_profile(redis, user_id, profile_json)
    return Response(profile_json, media_type="application/json")


@router.patch("/users/me", response_model=ProfileResponse)
async def update_profile(
    body: UpdateProfileRequest,
    user_id: CurrentUserId,
    session: SessionDep,
    redis: RedisDep,
) -> User:
    # One UPDATE ... RETURNING: changes the row and reads it back in a single
    # round trip. updated_at uses the database clock, like created_at.
    result = await session.execute(
        update(User)
        .where(User.id == user_id)
        .values(display_name=body.display_name, updated_at=func.now())
        .returning(User)
    )
    user = result.scalar_one_or_none()
    if user is None:
        raise unauthorized()
    await session.commit()
    # After the commit, never before: a read in between would cache the old row
    # again, and it would stay for a whole TTL.
    await cache.delete_profile(redis, user_id)
    return user
