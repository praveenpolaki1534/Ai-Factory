"""ORM mappings for project tables (05 §4.2). The schema is owned by 0003_projects_documents."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, ForeignKeyConstraint, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from aifp.core.db import Base


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id"))
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(String(63))
    description: Mapped[str | None] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="created")
    app_type: Mapped[str | None] = mapped_column(Text)
    tech_stack: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    source_stack: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    target_stack: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ai_mode: Mapped[str] = mapped_column(Text, server_default="balanced")
    autonomy: Mapped[str] = mapped_column(Text, server_default="supervised")
    visibility: Mapped[str] = mapped_column(Text, server_default="private")
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default="now()"
    )
    created_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


class ProjectMember(Base):
    __tablename__ = "project_members"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"], ["projects.organization_id", "projects.id"]
        ),
    )

    organization_id: Mapped[UUID] = mapped_column()
    project_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    role: Mapped[str] = mapped_column(Text)
    added_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
