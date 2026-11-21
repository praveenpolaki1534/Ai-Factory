"""Recording audit events and reading an account's activity.

    from app.modules.audit.service import client_of, record

    record(db, user, "invoices.exported", request=request, detail={"count": 42})
    db.commit()

``record`` adds the row to the caller's transaction: it is saved with the change it describes,
or not at all. Put names of what changed in ``detail``, never passwords, tokens or the values of
personal fields.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.pagination import paginate
from app.modules.audit.models import AuditEvent
from app.modules.users.models import User

MAX_USER_AGENT = 300


def client_of(request: Request | None) -> tuple[str | None, str | None]:
    """The caller's address and browser (``User-Agent``, cut to fit the column)."""
    if request is None:
        return None, None
    ip = request.client.host if request.client else None
    agent = request.headers.get("user-agent")
    return ip, agent[:MAX_USER_AGENT] if agent else None


def record(
    db: Session,
    user: User | uuid.UUID,
    action: str,
    *,
    request: Request | None = None,
    actor: User | None = None,
    detail: dict[str, Any] | None = None,
) -> AuditEvent:
    """Add an event about ``user`` to ``db`` (the caller commits)."""
    ip, agent = client_of(request)
    user_id = user.id if isinstance(user, User) else user
    event = AuditEvent(
        user_id=user_id,
        actor_id=actor.id if actor is not None and actor.id != user_id else None,
        action=action,
        detail=detail or {},
        ip_address=ip,
        user_agent=agent,
    )
    db.add(event)
    return event


def activity(db: Session, user: User, *, limit: int, offset: int) -> tuple[list[AuditEvent], int]:
    """The events about ``user``, newest first, one page of them."""
    stmt = (
        select(AuditEvent)
        .where(AuditEvent.user_id == user.id)
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id)
    )
    return paginate(db, stmt, limit=limit, offset=offset)
