"""Request and response models for signing in and the own account."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.modules.users.schemas import Name, Password, UserOut


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class RegisterIn(BaseModel):
    email: EmailStr
    full_name: Name
    password: Password


class TokenOut(BaseModel):
    """A session: the access token, sent back as ``Authorization: Bearer``, and its user. The
    refresh token is never in a body: it travels in the HttpOnly cookie only."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds the access token is valid for
    user: UserOut


class ProfileUpdate(BaseModel):
    full_name: Name


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: Password


class SessionOut(BaseModel):
    """A signed-in browser (a refresh token family)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    started_at: datetime
    last_active_at: datetime
    expires_at: datetime
    ip_address: str | None = None
    user_agent: str | None = None
    current: bool


class SessionsRevoked(BaseModel):
    revoked: int  # how many sessions ended
