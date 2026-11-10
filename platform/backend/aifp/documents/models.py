"""ORM mapping for ``project_documents`` (05 §4.2). Schema owned by 0003_projects_documents."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    LargeBinary,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from aifp.core.db import Base


class ProjectDocument(Base):
    __tablename__ = "project_documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "project_id"], ["projects.organization_id", "projects.id"]
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID] = mapped_column()
    project_id: Mapped[UUID] = mapped_column()
    filename: Mapped[str] = mapped_column(Text)
    extension: Mapped[str | None] = mapped_column(Text)
    declared_media_type: Mapped[str | None] = mapped_column(Text)
    media_type: Mapped[str] = mapped_column(Text)
    doc_kind: Mapped[str] = mapped_column(Text, server_default="other")
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[bytes] = mapped_column(LargeBinary)
    object_key: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="uploaded")
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    page_count: Mapped[int | None] = mapped_column(Integer)
    char_count: Mapped[int | None] = mapped_column(Integer)
    token_count: Mapped[int | None] = mapped_column(Integer)
    language: Mapped[str | None] = mapped_column(Text)
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, server_default="{}")
    injection_scan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    quarantined_chunks: Mapped[int] = mapped_column(Integer, server_default="0")
    duplicate_of_id: Mapped[UUID | None] = mapped_column(ForeignKey("project_documents.id"))
    supersedes_id: Mapped[UUID | None] = mapped_column(ForeignKey("project_documents.id"))
    uploaded_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    ingested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
