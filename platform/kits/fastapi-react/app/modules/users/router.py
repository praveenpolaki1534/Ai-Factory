"""User management for administrators: ``/api/v1/users``."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from app.core.deps import DbSession, require_roles
from app.core.roles import ADMIN
from app.modules.audit.service import record
from app.modules.users import service
from app.modules.users.models import User
from app.modules.users.schemas import UserCreate, UserOut, UserPage, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])
Admin = Annotated[User, Depends(require_roles(ADMIN))]


def _found(db: DbSession, user_id: uuid.UUID) -> User:
    user = service.get(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


def _audit_changes(
    db: DbSession, request: Request, admin: User, user: User, *, role: str | None, is_active: bool | None
) -> None:
    """The person's Activity shows what an administrator changed on their account."""
    if role is not None and role != user.role:
        record(db, user, "users.role_changed", request=request, actor=admin, detail={"role": role})
    if is_active is not None and is_active != user.is_active:
        action = "users.reactivated" if is_active else "users.deactivated"
        record(db, user, action, request=request, actor=admin)


@router.get("", response_model=UserPage)
def list_users(
    db: DbSession,
    _: Admin,
    search: Annotated[str | None, Query(max_length=200)] = None,
    role: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> UserPage:
    users, total = service.list_users(db, search=search, role=role, page=page, size=size)
    return UserPage(items=[UserOut.model_validate(u) for u in users], total=total, page=page, size=size)


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, db: DbSession, _: Admin) -> User:
    try:
        return service.create_user(
            db, email=body.email, full_name=body.full_name, password=body.password, role=body.role
        )
    except service.EmailTaken:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="An account with this email exists"
        ) from None


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: uuid.UUID, db: DbSession, _: Admin) -> User:
    return _found(db, user_id)


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, body: UserUpdate, db: DbSession, admin: Admin, request: Request) -> User:
    user = _found(db, user_id)
    if user.id == admin.id and (body.is_active is False or body.role not in (None, ADMIN)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot remove your own administrator rights or deactivate yourself",
        )
    _audit_changes(db, request, admin, user, role=body.role, is_active=body.is_active)
    return service.update_user(db, user, full_name=body.full_name, role=body.role, is_active=body.is_active)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_user(user_id: uuid.UUID, db: DbSession, admin: Admin, request: Request) -> Response:
    user = _found(db, user_id)
    if user.id == admin.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot deactivate yourself")
    _audit_changes(db, request, admin, user, role=None, is_active=False)
    service.update_user(db, user, is_active=False)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
