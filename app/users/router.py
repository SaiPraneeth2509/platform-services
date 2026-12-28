"""HTTP endpoints for the users module."""

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from uuid_utils.compat import uuid7

from app.cache import RedisDep
from app.config import SettingsDep
from app.db import SessionDep
from app.users import cache
from app.users.auth import CurrentUserId, unauthorized
from app.users.models import User
from app.users.passwords import (
    DUMMY_HASH,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.users.schemas import (
    LoginRequest,
    ProfileResponse,
    SignUpRequest,
    SignUpResponse,
    TokenResponse,
    UpdateProfileRequest,
)
from app.users.tokens import LIFETIME, create_access_token

router = APIRouter(prefix="/v1", tags=["users"])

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
        await session.commit()

    return TokenResponse(
        access_token=create_access_token(user.id, settings.jwt_secret),
        expires_in=int(LIFETIME.total_seconds()),
    )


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
