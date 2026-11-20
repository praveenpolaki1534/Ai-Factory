"""Audit log writer (05 §9, 09). Append-only; called explicitly by services.

Rows are written in the caller's transaction, so an audited state change and its audit row commit
or roll back together. ``details`` pass through the same redaction as logs: never put secrets here.
Denied attempts on sensitive actions are recorded with ``outcome="denied"``.
When the request uses a personal API token (:mod:`aifp.iam.grants`), user actions are attributed
to the token (``actor_type="api_token"``, ``actor_id`` = token id) and the user id moves to
``details.user_id`` (FR-IAM-07: token usage is audited).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Identity, Text, text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from aifp.core.db import Base
from aifp.core.logging import redaction_processor
from aifp.iam.grants import grant_for

ActorType = Literal["user", "api_token", "system", "agent"]
Outcome = Literal["success", "denied", "failure"]


class AuditLog(Base):
    """Read mapping (audit UI, tests). Writes go through :func:`record` only."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    organization_id: Mapped[UUID | None] = mapped_column()
    project_id: Mapped[UUID | None] = mapped_column()
    actor_type: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    target_type: Mapped[str | None] = mapped_column(Text)
    target_id: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


_INSERT = text(
    "INSERT INTO audit_logs (organization_id, project_id, actor_type, actor_id, action, "
    "target_type, target_id, outcome, ip, user_agent, request_id, details) VALUES ("
    ":organization_id, :project_id, :actor_type, :actor_id, :action, :target_type, :target_id, "
    ":outcome, CAST(:ip AS inet), :user_agent, :request_id, CAST(:details AS jsonb))"
)


@dataclass(frozen=True, slots=True)
class RequestMeta:
    """Request facts recorded with audit rows; built by the HTTP layer."""

    ip: str | None = None
    user_agent: str | None = None
    request_id: str | None = None


async def record(
    session: AsyncSession,
    *,
    action: str,
    meta: RequestMeta,
    actor_id: UUID | str | None,
    actor_type: ActorType = "user",
    organization_id: UUID | None = None,
    project_id: UUID | None = None,
    target_type: str | None = None,
    target_id: UUID | str | None = None,
    outcome: Outcome = "success",
    details: dict[str, Any] | None = None,
) -> None:
    details = dict(details or {})
    grant = grant_for(session, actor_id) if actor_type == "user" else None
    if grant is not None:
        details["user_id"] = str(actor_id)
        actor_type, actor_id = "api_token", grant.token_id
    safe_details = redaction_processor(None, "audit", details)
    # A plain INSERT with no RETURNING and no client-side id. Rows with organization_id IS NULL
    # (auth events before any org context) are insertable but unreadable by tenants, and RETURNING
    # would require read access under RLS; `id` is GENERATED ALWAYS.
    await session.execute(
        _INSERT,
        {
            "organization_id": organization_id,
            "project_id": project_id,
            "actor_type": actor_type,
            "actor_id": str(actor_id) if actor_id is not None else None,
            "action": action,
            "target_type": target_type,
            "target_id": str(target_id) if target_id is not None else None,
            "outcome": outcome,
            "ip": meta.ip,
            "user_agent": meta.user_agent[:512] if meta.user_agent else None,
            "request_id": meta.request_id,
            "details": json.dumps(safe_details, default=str),
        },
    )


def anonymised(details: Any) -> Any:
    """``details`` with every name gone (05 §11 step 4): what an anonymised entry keeps.

    Kept: numbers, booleans, nulls and identifiers (UUID strings), in the same structure, so the
    counts and ids of an entry stay. Every other string (a name, a slug, an e-mail address, a
    title, a file name, a message) is dropped, with no attempt to guess which ones are safe.
    """
    if isinstance(details, dict):
        kept = {key: anonymised(value) for key, value in details.items()}
        return {key: value for key, value in kept.items() if value is not _DROP}
    if isinstance(details, list):
        return [item for item in (anonymised(v) for v in details) if item is not _DROP]
    if details is None or isinstance(details, bool | int | float):
        return details
    if isinstance(details, str):
        try:
            return str(UUID(details))
        except ValueError:
            return _DROP
    return _DROP


_DROP = object()
