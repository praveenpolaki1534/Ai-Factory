"""The ``refresh_tokens`` table: every refresh token handed out, by the SHA-256 of its value.

A token belongs to a family: one sign-in and every token rotated from it. Using a token revokes it
as its successor is issued, so ``revoked_at`` is set on a used token as on a revoked one; either
presented again revokes the whole family (reuse detection, see ``service.py``). A family is what
the person sees as one session (Account > Security): its first token's ``created_at`` is when they
signed in, its newest one's when the browser was last seen, with that browser and address.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class RefreshToken(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Never the token itself: a copy of the table cannot be replayed as cookies.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    family_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Used (rotated) or revoked (sign-out, reuse, password change, deactivated account).
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # The browser that was given the token, for the sessions list.
    user_agent: Mapped[str | None] = mapped_column(String(300), default=None)
    ip_address: Mapped[str | None] = mapped_column(String(64), default=None)
