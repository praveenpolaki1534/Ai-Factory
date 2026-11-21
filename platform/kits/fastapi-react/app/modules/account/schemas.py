"""Request and response models for the own account (``/api/v1/account``)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Any, Literal
from zoneinfo import available_timezones

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, field_validator

from app.modules.account.notifications import BY_KEY
from app.modules.users.schemas import Name

# How dates and numbers are written, when the person picks one instead of their locale's.
DATE_FORMATS = ("dd/mm/yyyy", "mm/dd/yyyy", "yyyy-mm-dd", "d mmm yyyy")
NUMBER_FORMATS = ("1,234.56", "1.234,56", "1 234,56", "12,34,567.89")
_LOCALE = re.compile(r"^[a-z]{2,3}(-[A-Z][a-z]{3})?(-(?:[A-Z]{2}|\d{3}))?$")
_PHONE_SEPARATORS = re.compile(r"[\s\-.()]")
_E164 = re.compile(r"^\+[1-9]\d{6,14}$")


def _blank_to_none(value: Any) -> Any:
    """Text fields: surrounding spaces go, and an empty value clears the field."""
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


@lru_cache(maxsize=1)
def _zones() -> frozenset[str]:
    return frozenset(available_timezones()) | {"UTC"}


def check_timezone(value: str | None) -> str | None:
    if value is not None and value not in _zones():
        raise ValueError("must be a time zone such as Asia/Kolkata or Europe/London")
    return value


def check_locale(value: str | None) -> str | None:
    if value is not None and not _LOCALE.match(value):
        raise ValueError("must be a language tag such as en-IN or fr-FR")
    return value


def check_phone(value: str | None) -> str | None:
    """A number in international format, kept as +<country code><number> (E.164)."""
    if value is None:
        return None
    number = _PHONE_SEPARATORS.sub("", value)
    if number.startswith("00"):
        number = "+" + number[2:]
    if not _E164.match(number):
        raise ValueError("must be an international number with its country code, such as +91 98765 43210")
    return number


OptionalText = Annotated[Annotated[str, Field(max_length=100)] | None, BeforeValidator(_blank_to_none)]
TimeZone = Annotated[str | None, BeforeValidator(_blank_to_none), AfterValidator(check_timezone)]
Locale = Annotated[str | None, BeforeValidator(_blank_to_none), AfterValidator(check_locale)]
Phone = Annotated[str | None, BeforeValidator(_blank_to_none), AfterValidator(check_phone)]
DateFormat = Annotated[
    Literal["dd/mm/yyyy", "mm/dd/yyyy", "yyyy-mm-dd", "d mmm yyyy"] | None,
    BeforeValidator(_blank_to_none),
]
NumberFormat = Annotated[
    Literal["1,234.56", "1.234,56", "1 234,56", "12,34,567.89"] | None,
    BeforeValidator(_blank_to_none),
]


class ProfileUpdate(BaseModel):
    """The fields to change; a field left out stays as it is, an empty one is cleared."""

    full_name: Name | None = None
    display_name: OptionalText = None
    job_title: OptionalText = None
    phone: Phone = None
    timezone: TimeZone = None
    locale: Locale = None
    date_format: DateFormat = None
    number_format: NumberFormat = None

    @field_validator("full_name", mode="before")
    @classmethod
    def _name(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class PreferencesUpdate(BaseModel):
    theme: Literal["light", "dark", "system"] | None = None
    density: Literal["comfortable", "compact"] | None = None
    # Topic key -> on/off; topics left out keep their setting.
    notifications: dict[str, bool] | None = None

    @field_validator("notifications")
    @classmethod
    def _known_topics(cls, value: dict[str, bool] | None) -> dict[str, bool] | None:
        unknown = sorted(set(value or {}) - set(BY_KEY))
        if unknown:
            raise ValueError(f"unknown topics: {', '.join(unknown)}")
        return value


class NotificationOut(BaseModel):
    key: str
    label: str
    description: str
    enabled: bool


class AccountOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    created_at: datetime
    last_login_at: datetime | None
    full_name: str
    display_name: str | None
    job_title: str | None
    phone: str | None
    avatar_url: str | None
    timezone: str | None
    locale: str | None
    date_format: str | None
    number_format: str | None
    theme: str
    density: str
    notifications: list[NotificationOut]


class Actor(BaseModel):
    id: uuid.UUID
    full_name: str


class ActivityOut(BaseModel):
    id: uuid.UUID
    action: str
    created_at: datetime
    ip_address: str | None
    user_agent: str | None
    detail: dict[str, Any]
    # Someone else who made the change (an administrator); empty when it was the person.
    actor: Actor | None
