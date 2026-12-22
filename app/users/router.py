"""HTTP endpoints for the users module."""

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError
from uuid_utils.compat import uuid7

from app.db import SessionDep
from app.users.models import User
from app.users.passwords import hash_password
from app.users.schemas import SignUpRequest, SignUpResponse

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
