"""The ``users`` table: the account, the person's profile and their preferences."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.roles import DEFAULT_ROLE
from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)  # stored lowercase
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(50), index=True, default=DEFAULT_ROLE)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    # Profile (app/modules/account): how the person is shown and reached. Empty: not given.
    display_name: Mapped[str | None] = mapped_column(String(100), default=None)
    job_title: Mapped[str | None] = mapped_column(String(100), default=None)
    phone: Mapped[str | None] = mapped_column(String(20), default=None)  # E.164: +919876543210
    # The storage key of the profile picture (app/core/storage.py), avatars/<user id>/<random>.<ext>.
    avatar_key: Mapped[str | None] = mapped_column(String(200), default=None)
    # Regional formats. Empty: the browser's own (its time zone, language and conventions).
    timezone: Mapped[str | None] = mapped_column(String(64), default=None)  # IANA: Asia/Kolkata
    locale: Mapped[str | None] = mapped_column(String(35), default=None)  # BCP 47: en-IN
    date_format: Mapped[str | None] = mapped_column(String(20), default=None)
    number_format: Mapped[str | None] = mapped_column(String(20), default=None)
    # Preferences: appearance and which emails the person wants (topic -> on/off).
    theme: Mapped[str] = mapped_column(String(10), default="system", server_default="system")
    density: Mapped[str] = mapped_column(String(12), default="comfortable", server_default="comfortable")
    notifications: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict)
