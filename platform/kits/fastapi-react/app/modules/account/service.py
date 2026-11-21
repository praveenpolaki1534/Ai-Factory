"""The own account: profile changes, the profile picture, preferences and the activity list."""

from __future__ import annotations

import logging
import secrets
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.storage import StorageError, get_storage
from app.db.base import as_utc
from app.modules.account.notifications import TOPICS, enabled
from app.modules.account.schemas import AccountOut, ActivityOut, Actor, NotificationOut
from app.modules.audit.models import AuditEvent
from app.modules.users.models import User
from app.modules.users.schemas import avatar_url

log = logging.getLogger(__name__)

# What a profile picture may be: recognised by its first bytes, never by its name or by what the
# browser says it is. No SVG: it can carry scripts.
IMAGE_SIGNATURES: tuple[tuple[str, str, bytes, int], ...] = (
    ("png", "image/png", b"\x89PNG\r\n\x1a\n", 0),
    ("jpg", "image/jpeg", b"\xff\xd8\xff", 0),
    ("gif", "image/gif", b"GIF8", 0),
    ("webp", "image/webp", b"WEBP", 8),
)
CONTENT_TYPES = {ext: content_type for ext, content_type, _, _ in IMAGE_SIGNATURES}


class NotAnImage(Exception):
    """The upload is not a PNG, JPEG, GIF or WebP image."""


def image_type(data: bytes) -> str:
    """The extension of the image in ``data`` (png, jpg, gif, webp); raises :class:`NotAnImage`."""
    for ext, _, signature, at in IMAGE_SIGNATURES:
        if data[at : at + len(signature)] == signature and (ext != "webp" or data[:4] == b"RIFF"):
            return ext
    raise NotAnImage


def account_out(user: User) -> AccountOut:
    return AccountOut(
        id=user.id,
        email=user.email,
        role=user.role,
        created_at=as_utc(user.created_at) or user.created_at,
        last_login_at=as_utc(user.last_login_at),
        full_name=user.full_name,
        display_name=user.display_name,
        job_title=user.job_title,
        phone=user.phone,
        avatar_url=avatar_url(user.avatar_key),
        timezone=user.timezone,
        locale=user.locale,
        date_format=user.date_format,
        number_format=user.number_format,
        theme=user.theme or "system",
        density=user.density or "comfortable",
        notifications=[
            NotificationOut(
                key=topic.key,
                label=topic.label,
                description=topic.description,
                enabled=enabled(user, topic.key),
            )
            for topic in TOPICS
        ],
    )


def apply(user: User, changes: dict[str, Any]) -> list[str]:
    """Set ``changes`` on ``user``; the names of the fields that really changed."""
    changed = [name for name, value in changes.items() if getattr(user, name) != value]
    for name in changed:
        setattr(user, name, changes[name])
    return changed


def set_notifications(user: User, settings: dict[str, bool]) -> list[str]:
    """Turn email topics on or off; the keys that changed."""
    changed = [key for key, value in settings.items() if enabled(user, key) != value]
    current = dict(user.notifications or {})
    current.update(settings)
    user.notifications = current  # a new dict: the JSON column sees the change
    return changed


def save_avatar(user: User, data: bytes) -> str | None:
    """Store ``data`` as the picture of ``user`` and point the account at it (the caller commits).
    Returns the key of the picture it replaces, to delete once committed."""
    ext = image_type(data)
    key = f"avatars/{user.id}/{secrets.token_hex(16)}.{ext}"
    get_storage().save(key, data, content_type=CONTENT_TYPES[ext])
    previous = user.avatar_key
    user.avatar_key = key
    return previous


def delete_file(key: str | None) -> None:
    if not key:
        return
    try:
        get_storage().delete(key)
    except StorageError:
        log.warning("could not delete the old profile picture %s", key)


def activity(db: Session, events: list[AuditEvent]) -> list[ActivityOut]:
    """The events, with the name of whoever else made each change."""
    actor_ids = {event.actor_id for event in events if event.actor_id is not None}
    names: dict[Any, str] = {}
    if actor_ids:
        names = {
            row[0]: row[1]
            for row in db.execute(select(User.id, User.full_name).where(User.id.in_(actor_ids)))
        }
    return [
        ActivityOut(
            id=event.id,
            action=event.action,
            created_at=as_utc(event.created_at) or event.created_at,
            ip_address=event.ip_address,
            user_agent=event.user_agent,
            detail=event.detail or {},
            actor=(
                Actor(id=event.actor_id, full_name=names[event.actor_id])
                if event.actor_id is not None and event.actor_id in names
                else None
            ),
        )
        for event in events
    ]
