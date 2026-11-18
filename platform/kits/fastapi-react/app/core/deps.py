"""Request dependencies: the database session, the signed-in user and role checks.

    @router.get("/reports")
    def reports(db: DbSession, user: CurrentUser) -> ...

    @router.post("/courses")
    def create(db: DbSession, user: Annotated[User, Depends(require_roles("admin", "instructor"))])
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.db.session import get_db
from app.modules.users.models import User

bearer = HTTPBearer(auto_error=False)
DbSession = Annotated[Session, Depends(get_db)]


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> User:
    if credentials is None:
        raise _unauthorized("Not signed in")
    try:
        claims = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(str(claims.get("sub")))
    except (jwt.PyJWTError, ValueError):
        raise _unauthorized("The session has expired; sign in again") from None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized("The account is not active")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: str) -> Callable[[User], User]:
    """A dependency that lets only users with one of ``roles`` through (403 otherwise)."""

    def check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission for this action",
            )
        return user

    return check
