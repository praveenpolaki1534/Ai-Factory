"""API token grants carried by a request's database session (09 SC-03, 13 §1.2-1.4).

A bearer request binds its token to the request's ``AsyncSession`` (``session.info``). Every role
lookup for that user reads it:

- :func:`aifp.iam.service.membership_role` hides every organization except the token's (404);
- :func:`aifp.iam.service.org_role` and project access cap roles by the token's scope;
- :func:`aifp.iam.audit.record` attributes the action to the token.

Binding to the session, rather than threading the token through every service call, means a new
route that resolves roles the usual way cannot forget the restriction. A grant applies only to the
token's own user; looking up another user's role (e.g. "is the invitee a member?") is unaffected.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from aifp.iam.policy import TokenScope

_KEY = "aifp.token_grant"


@dataclass(frozen=True, slots=True)
class TokenGrant:
    token_id: UUID
    user_id: UUID
    organization_id: UUID
    scope: TokenScope


def bind_grant(session: AsyncSession, grant: TokenGrant | None) -> None:
    if grant is None:
        session.info.pop(_KEY, None)
    else:
        session.info[_KEY] = grant


def grant_for(session: AsyncSession, user_id: UUID | str | None) -> TokenGrant | None:
    """The grant restricting ``user_id`` in this session, if the request uses that user's token."""
    grant = session.info.get(_KEY)
    if not isinstance(grant, TokenGrant) or user_id is None:
        return None
    return grant if str(grant.user_id) == str(user_id) else None


def scope_for(session: AsyncSession, user_id: UUID | str | None) -> TokenScope | None:
    grant = grant_for(session, user_id)
    return grant.scope if grant is not None else None
