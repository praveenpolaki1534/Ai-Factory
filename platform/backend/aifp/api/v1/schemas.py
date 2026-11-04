"""Shared response/request models for /api/v1 (13 §1.1, §2.0).

Timestamps serialise as RFC 3339 UTC with ``Z`` and millisecond precision. Absent optional values
are ``null``, never omitted. Request bodies reject unknown fields.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

from aifp.iam.models import Organization, User
from aifp.iam.policy import OrgRole


def _rfc3339(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


Timestamp = Annotated[datetime, PlainSerializer(_rfc3339, return_type=str, when_used="json")]

Email = Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]
Name = Annotated[str, Field(min_length=1, max_length=120)]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserRef(ResponseModel):
    id: UUID
    email: str
    display_name: str


class UserOut(UserRef):
    is_platform_admin: bool
    email_verified_at: Timestamp | None
    default_organization_id: UUID | None
    settings: dict[str, Any]
    created_at: Timestamp


class OrgWithRole(ResponseModel):
    id: UUID
    name: str
    slug: str
    role: OrgRole


def user_out(user: User) -> UserOut:
    return UserOut.model_validate(user)


def org_with_role(org: Organization, role: OrgRole) -> OrgWithRole:
    return OrgWithRole(id=org.id, name=org.name, slug=org.slug, role=role)


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None
