"""Password reset and email verification (13 §2.1; 02 FR-IAM-05; 09 SC-01).

- Reset tokens live 30 minutes, are single-use, and a successful reset revokes every session and
  clears a lockout. Requesting a reset never reveals whether the account exists: the caller
  answers ``204`` either way and sends mail in the background.
- Verification tokens live 24 hours. Reset and invitation acceptance also prove control of the
  address, so they mark it verified too.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import field_error
from aifp.core.mailer import Email
from aifp.core.security import hash_password
from aifp.iam import audit, tokens
from aifp.iam.audit import RequestMeta
from aifp.iam.models import User
from aifp.iam.service import _password_or_422, _revoke_sessions, get_user
from aifp.iam.tokens import TokenPurpose, now_utc

INVALID_LINK = "This link is invalid or has expired. Request a new one."


async def request_password_reset(
    session: AsyncSession, *, email: str, app_base_url: str, meta: RequestMeta
) -> Email | None:
    """A reset email for an active password account, or None. Callers must not reveal which."""
    user = await session.scalar(
        select(User).where(User.email == email.strip(), User.deleted_at.is_(None))
    )
    known = user is not None and user.password_hash is not None
    await audit.record(
        session,
        action="auth.password_reset_request",
        meta=meta,
        actor_id=user.id if user is not None else None,
        target_type="user" if user is not None else None,
        target_id=user.id if user is not None else None,
        outcome="success" if known else "failure",
    )
    if user is None or not known:
        return None
    await tokens.retire_for_user(session, user_id=user.id, purpose=TokenPurpose.PASSWORD_RESET)
    _, raw = await tokens.issue(session, purpose=TokenPurpose.PASSWORD_RESET, user_id=user.id)
    url = tokens.link(app_base_url, "/reset-password", raw)
    return Email(
        to=user.email,
        subject="Reset your AI Factory password",
        text=(
            f"Hello {user.display_name},\n\n"
            "Someone asked to reset the password of your AI Factory account. "
            "If it was you, open this link within 30 minutes:\n\n"
            f"{url}\n\n"
            "If you did not ask for this, ignore this email; your password stays the same.\n"
        ),
    )


async def reset_password(
    session: AsyncSession, *, raw_token: str, new_password: str, meta: RequestMeta
) -> UUID:
    """Set a new password from a reset token. Returns the user id."""
    normalized = _password_or_422(new_password, "new_password")  # before consuming the token
    token = await tokens.find_valid(
        session, purpose=TokenPurpose.PASSWORD_RESET, raw=raw_token, lock=True
    )
    if token is None or token.user_id is None:
        raise field_error("token", INVALID_LINK, "token_invalid")
    user = await get_user(session, token.user_id)
    now = now_utc()
    token.used_at = now
    user.password_hash = hash_password(normalized)
    user.failed_login_count = 0
    user.locked_until = None
    if user.email_verified_at is None:
        user.email_verified_at = now  # the link reached this mailbox
    await _revoke_sessions(session, user.id)
    await session.flush()
    await audit.record(
        session,
        action="auth.password_reset",
        meta=meta,
        actor_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    return user.id


async def verification_email(session: AsyncSession, *, user: User, app_base_url: str) -> Email:
    """Issue a fresh verification token (older ones stop working) and its email."""
    await tokens.retire_for_user(session, user_id=user.id, purpose=TokenPurpose.EMAIL_VERIFY)
    _, raw = await tokens.issue(
        session,
        purpose=TokenPurpose.EMAIL_VERIFY,
        user_id=user.id,
        payload={"email": user.email.lower()},
    )
    url = tokens.link(app_base_url, "/verify-email", raw)
    return Email(
        to=user.email,
        subject="Confirm your email for AI Factory",
        text=(
            f"Hello {user.display_name},\n\n"
            "Confirm that this is your email address by opening this link within 24 hours:\n\n"
            f"{url}\n\n"
            "If you did not create an AI Factory account, ignore this email.\n"
        ),
    )


async def verify_email(session: AsyncSession, *, raw_token: str, meta: RequestMeta) -> UUID:
    token = await tokens.find_valid(
        session, purpose=TokenPurpose.EMAIL_VERIFY, raw=raw_token, lock=True
    )
    if token is None or token.user_id is None:
        raise field_error("token", INVALID_LINK, "token_invalid")
    user = await get_user(session, token.user_id)
    if token.payload.get("email") != user.email.lower():
        raise field_error("token", INVALID_LINK, "token_invalid")  # address changed since
    token.used_at = now_utc()
    if user.email_verified_at is None:
        user.email_verified_at = token.used_at
    await session.flush()
    await audit.record(
        session,
        action="user.email_verify",
        meta=meta,
        actor_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    return user.id
