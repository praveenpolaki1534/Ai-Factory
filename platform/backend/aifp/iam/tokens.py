"""One-time tokens in ``user_tokens`` (05 §4.1; 09 SC-01).

The raw token is 32 random bytes (base64url) and appears only in an emailed link; the table holds
``sha256(raw)``. Links put the token in the URL fragment (``#token=…``), which browsers never send
to servers, so it cannot leak through access logs or ``Referer`` headers. Consuming a token locks
its row, so a token works once even under concurrent requests.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.core.security import hash_token, new_token
from aifp.iam.models import UserToken

RAW_TOKEN_MIN_LENGTH = 16
RAW_TOKEN_MAX_LENGTH = 128


class TokenPurpose(StrEnum):
    EMAIL_VERIFY = "email_verify"
    PASSWORD_RESET = "password_reset"  # noqa: S105  # a purpose name, not a secret
    ORG_INVITE = "org_invite"


TTL: dict[TokenPurpose, timedelta] = {
    TokenPurpose.PASSWORD_RESET: timedelta(minutes=30),  # 09 SC-01
    TokenPurpose.EMAIL_VERIFY: timedelta(hours=24),
    TokenPurpose.ORG_INVITE: timedelta(days=7),  # 02 FR-IAM-02
}


def now_utc() -> datetime:
    return datetime.now(UTC)


async def issue(
    session: AsyncSession,
    *,
    purpose: TokenPurpose,
    user_id: UUID | None,
    payload: dict[str, Any] | None = None,
) -> tuple[UserToken, str]:
    """Store a new token and return it with its raw value (for the email link only)."""
    raw, digest = new_token()
    token = UserToken(
        id=uuid7(),
        user_id=user_id,
        purpose=purpose.value,
        token_hash=digest,
        payload=payload or {},
        expires_at=now_utc() + TTL[purpose],
    )
    session.add(token)
    await session.flush()
    return token, raw


async def find_valid(
    session: AsyncSession, *, purpose: TokenPurpose, raw: str, lock: bool = False
) -> UserToken | None:
    """The unused, unexpired token for ``raw``; ``lock`` holds its row until commit."""
    if not RAW_TOKEN_MIN_LENGTH <= len(raw) <= RAW_TOKEN_MAX_LENGTH:
        return None
    statement = select(UserToken).where(
        UserToken.token_hash == hash_token(raw),
        UserToken.purpose == purpose.value,
        UserToken.used_at.is_(None),
        UserToken.expires_at > now_utc(),
    )
    if lock:
        statement = statement.with_for_update()
    return await session.scalar(statement)


async def retire_for_user(session: AsyncSession, *, user_id: UUID, purpose: TokenPurpose) -> None:
    """Invalidate a user's outstanding tokens of one purpose (a new one replaces them)."""
    await session.execute(
        update(UserToken)
        .where(
            UserToken.user_id == user_id,
            UserToken.purpose == purpose.value,
            UserToken.used_at.is_(None),
        )
        .values(used_at=now_utc())
    )


def link(app_base_url: str, path: str, raw: str) -> str:
    return f"{app_base_url.rstrip('/')}{path}#token={raw}"
