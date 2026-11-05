"""Personal API tokens (13 §2.3, 09 SC-03, FR-IAM-07).

- Format ``aifp_pat_<32 random bytes, base64url>`` (43 characters after the prefix). Only the
  SHA-256 of the whole token is stored; the plain token is returned once, by :func:`create_token`.
- A token is bound to one organization and carries scopes (``read`` ⊂ ``write`` ⊂ ``admin``). Its
  rights are the intersection of the broadest scope and the user's current roles there
  (:mod:`aifp.iam.policy`, :mod:`aifp.iam.grants`), so a role change or removal applies at once.
- Every token expires, after at most 90 days. ``last_used_at``/``last_used_ip`` are written at most
  once a minute per token (or when the address changes).
- Tokens are revoked, never deleted by the API (audit). Removing a member revokes their tokens for
  that organization.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.db import set_context, set_org
from aifp.core.errors import conflict, not_found
from aifp.core.ids import uuid7
from aifp.core.security import hash_token, new_token
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.grants import TokenGrant, grant_for
from aifp.iam.models import ApiToken, Organization
from aifp.iam.policy import OrgPermission, TokenScope, highest_scope
from aifp.iam.service import now_utc, require_org

TOKEN_PREFIX = "aifp_pat_"  # noqa: S105 - a format prefix, not a secret
TOKEN_FORMAT = re.compile(r"aifp_pat_[A-Za-z0-9_-]{43}")
DISPLAY_CHARS = 6  # 05 §4.1: token_prefix = 'aifp_pat_' + first 6 characters
MAX_LIFETIME_DAYS = 90
MAX_ACTIVE_TOKENS = 50  # per user and organization
USE_TOUCH_INTERVAL = timedelta(seconds=60)

_SCOPE_ORDER = list(TokenScope)
_LOOKUP = text(
    "SELECT id, organization_id, user_id, scopes, last_used_at, last_used_ip "
    "FROM aifp_api_token_lookup(:token_hash)"
)


@dataclass(frozen=True, slots=True)
class CreatedToken:
    token: ApiToken
    organization: Organization
    plain: str  # shown once


@dataclass(frozen=True, slots=True)
class ListedToken:
    token: ApiToken
    organization: Organization


def generate() -> tuple[str, bytes]:
    """A new plain token and the SHA-256 digest to store."""
    raw, _ = new_token()
    plain = f"{TOKEN_PREFIX}{raw}"
    return plain, hash_token(plain)


def display_prefix(plain: str) -> str:
    return plain[: len(TOKEN_PREFIX) + DISPLAY_CHARS]


def normalize_scopes(scopes: Iterable[TokenScope]) -> list[str]:
    unique = sorted(set(scopes), key=_SCOPE_ORDER.index)
    return [scope.value for scope in unique]


async def create_token(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    name: str,
    scopes: Iterable[TokenScope],
    expires_in_days: int,
    meta: RequestMeta,
) -> CreatedToken:
    """Issue a token for an organization the user belongs to (404 otherwise)."""
    if not 1 <= expires_in_days <= MAX_LIFETIME_DAYS:
        raise ValueError("expires_in_days out of range")  # the route validates first
    org, _ = await require_org(session, user_id, org_id, OrgPermission.VIEW)
    scope_list = normalize_scopes(scopes)
    now = now_utc()
    active = await session.scalar(
        select(func.count())
        .select_from(ApiToken)
        .where(
            ApiToken.organization_id == org_id,
            ApiToken.user_id == user_id,
            ApiToken.revoked_at.is_(None),
            ApiToken.expires_at > now,
        )
    )
    if int(active or 0) >= MAX_ACTIVE_TOKENS:
        raise conflict(
            f"You already have {MAX_ACTIVE_TOKENS} active tokens for this organization. "
            "Revoke one first."
        )
    plain, digest = generate()
    token = ApiToken(
        id=uuid7(),
        organization_id=org_id,
        user_id=user_id,
        name=name.strip(),
        token_prefix=display_prefix(plain),
        token_hash=digest,
        scopes=scope_list,
        expires_at=now + timedelta(days=expires_in_days),
        last_used_at=None,
        last_used_ip=None,
        revoked_at=None,
        created_at=now,
    )
    session.add(token)
    await session.flush()
    await audit.record(
        session,
        action="api_token.create",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="api_token",
        target_id=token.id,
        details={
            "name": token.name,
            "token_prefix": token.token_prefix,
            "scopes": scope_list,
            "expires_at": token.expires_at.isoformat(),
        },
    )
    return CreatedToken(token=token, organization=org, plain=plain)


async def list_tokens(session: AsyncSession, *, user_id: UUID) -> list[ListedToken]:
    """The user's unrevoked tokens (expired ones included), newest first.

    Readable without an org context through the ``own_api_tokens_read`` policy. With an API token,
    only that token's organization is listed.
    """
    query = (
        select(ApiToken, Organization)
        .join(Organization, Organization.id == ApiToken.organization_id)
        .where(
            ApiToken.user_id == user_id,
            ApiToken.revoked_at.is_(None),
            Organization.deleted_at.is_(None),
        )
        .order_by(ApiToken.created_at.desc(), ApiToken.id.desc())
    )
    grant = grant_for(session, user_id)
    if grant is not None:
        query = query.where(ApiToken.organization_id == grant.organization_id)
    rows = await session.execute(query)
    return [ListedToken(token=token, organization=org) for token, org in rows]


async def revoke_token(
    session: AsyncSession, *, user_id: UUID, token_id: UUID, meta: RequestMeta
) -> None:
    """Revoke one of the user's tokens. Unknown, foreign or already revoked → 404."""
    token = await session.get(ApiToken, token_id)
    grant = grant_for(session, user_id)
    if (
        token is None
        or token.user_id != user_id
        or token.revoked_at is not None
        or (grant is not None and token.organization_id != grant.organization_id)
    ):
        raise not_found()
    token.revoked_at = now_utc()
    await session.flush()
    # The audit row belongs to the token's organization (tenant table).
    await set_org(session, token.organization_id)
    await audit.record(
        session,
        action="api_token.revoke",
        meta=meta,
        actor_id=user_id,
        organization_id=token.organization_id,
        target_type="api_token",
        target_id=token.id,
        details={"name": token.name, "token_prefix": token.token_prefix},
    )


async def authenticate(session: AsyncSession, plain: str, *, ip: str | None) -> TokenGrant | None:
    """Resolve a bearer token to a grant, or None if it is malformed, unknown, expired or revoked.

    Runs inside the caller's transaction. ``aifp_api_token_lookup`` (0006) only returns valid
    tokens of current members of live organizations.
    """
    if not TOKEN_FORMAT.fullmatch(plain):
        return None
    row = (await session.execute(_LOOKUP, {"token_hash": hash_token(plain)})).first()
    if row is None:
        return None
    try:
        scope = highest_scope(row.scopes)
    except ValueError:
        return None
    grant = TokenGrant(
        token_id=row.id, user_id=row.user_id, organization_id=row.organization_id, scope=scope
    )
    now = now_utc()
    stale = row.last_used_at is None or now - row.last_used_at >= USE_TOUCH_INTERVAL
    moved = (str(row.last_used_ip) if row.last_used_ip is not None else None) != ip
    if stale or moved:
        await set_context(session, user_id=row.user_id, org_id=row.organization_id)
        await session.execute(
            update(ApiToken).where(ApiToken.id == row.id).values(last_used_at=now, last_used_ip=ip)
        )
    return grant
