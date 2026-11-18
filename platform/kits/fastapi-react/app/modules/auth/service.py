"""Refresh tokens: issued at sign-in, rotated at every use, revoked by family.

The browser keeps a token in an HttpOnly cookie (see ``router.py``); the database keeps only its
SHA-256. A family is one sign-in and every token rotated from it. Using a token revokes it and
issues its successor. A revoked token presented again means a copy of it is in someone else's hands
(or is being replayed), so its whole family is revoked: whoever holds a token of it signs in again.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_refresh_token, new_refresh_token
from app.db.base import as_utc, utcnow
from app.modules.auth.models import RefreshToken
from app.modules.users.models import User

log = logging.getLogger(__name__)


class RefreshRefused(Exception):
    """No session: the token is missing, unknown, expired, already used or revoked."""


class RefreshRaced(Exception):
    """Another request (a second tab) rotated this token moments ago: the browser now holds its
    successor, so asking again works. Nothing is revoked and no token is issued."""


# Two tabs that refresh at once send the same cookie; one wins. The other's token was spent a
# moment ago by a rotation, not stolen: within this window it is answered "try again" (no token,
# no revocation). Later, the same token coming back is reuse, and revokes its family.
REUSE_GRACE = timedelta(seconds=20)


class AccountDeactivated(Exception):
    """The token is good, but its account has been deactivated."""


def issue(db: Session, user: User, family_id: uuid.UUID | None = None) -> str:
    """A new refresh token for ``user``: in a new family (a sign-in), or in ``family_id`` (the
    family of the token it replaces). Added to ``db`` for the caller to commit. The token itself is
    returned for the cookie and kept nowhere else."""
    now = utcnow()
    # The person's expired tokens can never be used again: they go, so the table stays small.
    db.execute(
        delete(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.expires_at < now)
        .execution_options(synchronize_session=False)
    )
    token = new_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_refresh_token(token),
            family_id=family_id or uuid.uuid4(),
            expires_at=now + timedelta(days=settings.REFRESH_TOKEN_DAYS),
        )
    )
    return token


def rotate(db: Session, token: str | None) -> tuple[User, str]:
    """Spend ``token`` for its successor, and commit: ``(its user, the new token)``. Raises
    :class:`RefreshRefused`, :class:`RefreshRaced`, or :class:`AccountDeactivated` (after
    revoking the family)."""
    found = _find(db, token)
    if found is None:
        raise RefreshRefused("unknown refresh token")
    now = utcnow()
    if found.revoked_at is not None:
        if _just_rotated(db, found, now):
            raise RefreshRaced
        raise _reuse_detected(db, found, now)
    expires_at = as_utc(found.expires_at)
    if expires_at is None or expires_at <= now:
        raise RefreshRefused("expired refresh token")
    user = db.get(User, found.user_id)
    if user is None or not user.is_active:
        _revoke_family(db, found.family_id, now)
        db.commit()
        raise AccountDeactivated
    # Spent only if no other request spent it first: of two presenting it at once, one wins.
    claimed = db.scalar(
        update(RefreshToken)
        .where(RefreshToken.id == found.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
        .returning(RefreshToken.id)
    )
    if claimed is None:  # spent between the read and the update: by its sibling request
        db.rollback()
        raise RefreshRaced
    successor = issue(db, user, found.family_id)
    db.commit()
    return user, successor


def _just_rotated(db: Session, found: RefreshToken, now: datetime) -> bool:
    """Spent moments ago by a rotation, not by a revocation: its family still has a live token
    (a sign-out, a password change or a reuse revokes the whole family)."""
    revoked_at = as_utc(found.revoked_at)
    if revoked_at is None or now - revoked_at > REUSE_GRACE:
        return False
    live = db.scalar(
        select(RefreshToken.id).where(
            RefreshToken.family_id == found.family_id, RefreshToken.revoked_at.is_(None)
        )
    )
    return live is not None


def revoke(db: Session, token: str | None) -> None:
    """Signing out: revoke the family of ``token`` (nothing to do for an unknown one); commits."""
    found = _find(db, token)
    if found is not None:
        _revoke_family(db, found.family_id, utcnow())
        db.commit()


def revoke_others(db: Session, user: User, keep: str | None) -> None:
    """Revoke every session of ``user`` but the family of ``keep`` (the token of the browser that
    asks, when it sent one), in the caller's transaction: a password change."""
    stmt = update(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    kept = _find(db, keep)
    if kept is not None and kept.user_id == user.id:
        stmt = stmt.where(RefreshToken.family_id != kept.family_id)
    db.execute(stmt.values(revoked_at=utcnow()))


def _find(db: Session, token: str | None) -> RefreshToken | None:
    if not token:
        return None
    return db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(token)))


def _revoke_family(db: Session, family_id: uuid.UUID, now: datetime) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def _reuse_detected(db: Session, found: RefreshToken, now: datetime) -> RefreshRefused:
    """A spent or revoked token came back. Revoking its family makes every copy worthless; the
    person signs in again, and so would whoever took a copy."""
    _revoke_family(db, found.family_id, now)
    db.commit()
    log.warning(
        "a used or revoked refresh token was presented again; its session is revoked",
        extra={"user_id": str(found.user_id), "family_id": str(found.family_id)},
    )
    return RefreshRefused("refresh token reused")
