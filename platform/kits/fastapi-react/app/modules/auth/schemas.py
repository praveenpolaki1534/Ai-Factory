"""Request and response models for signing in and the own account."""

from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field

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
