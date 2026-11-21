"""Request and response models for accounts."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, computed_field

from app.core.roles import ROLES
from app.core.security import MAX_PASSWORD_BYTES

MIN_PASSWORD = 8


def check_password(value: str) -> str:
    if len(value) < MIN_PASSWORD:
        raise ValueError(f"must have at least {MIN_PASSWORD} characters")
    if len(value.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"must have at most {MAX_PASSWORD_BYTES} bytes")
    return value


def check_role(value: str) -> str:
    if value not in ROLES:
        raise ValueError(f"must be one of {', '.join(ROLES)}")
    return value


Password = Annotated[str, AfterValidator(check_password)]
Role = Annotated[str, AfterValidator(check_role)]
Name = Annotated[str, Field(min_length=1, max_length=200)]


AVATAR_ROUTE = "/api/v1/account/avatars/"


def avatar_url(key: str | None) -> str | None:
    """Where the profile picture stored at ``key`` (avatars/<user>/<file>) is served, or None."""
    return AVATAR_ROUTE + key.removeprefix("avatars/") if key else None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None = None
    # How the person is shown: the display name when they gave one, and their picture.
    display_name: str | None = None
    avatar_key: str | None = Field(default=None, exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def avatar_url(self) -> str | None:
        return avatar_url(self.avatar_key)


class UserCreate(BaseModel):
    email: EmailStr
    full_name: Name
    password: Password
    role: Role


class UserUpdate(BaseModel):
    full_name: Name | None = None
    role: Role | None = None
    is_active: bool | None = None


class UserPage(BaseModel):
    items: list[UserOut]
    total: int
    page: int
    size: int
