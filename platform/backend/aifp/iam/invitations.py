"""Organization invitations (13 §2.2; 02 FR-IAM-02; 09 SC-07).

- ``org:manage_members`` creates, lists and revokes invitations. Only owners may invite owners
  or admins (the same rule as role changes).
- A token is single-use and expires after 7 days. A new invitation for the same email replaces
  the pending one.
- Accepting requires the signed-in account's email to equal the invited email, so a forwarded
  link is useless to anyone else. Registering with a valid invitation creates the account (even
  when open sign-up is off), verifies its email and joins the organization.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.db import set_org
from aifp.core.errors import ProblemCode, conflict, field_error, forbidden, not_found, problem
from aifp.core.mailer import Email
from aifp.iam import audit, tokens
from aifp.iam.audit import RequestMeta
from aifp.iam.models import Organization, OrganizationMember, User, UserToken
from aifp.iam.policy import OrgPermission, OrgRole, can_assign_org_role
from aifp.iam.service import (
    IssuedSession,
    Membership,
    SessionPolicy,
    create_user,
    get_user,
    issue_session,
    require_org,
)
from aifp.iam.tokens import TokenPurpose, now_utc

INVALID_INVITE = "This invitation is invalid, was revoked or has expired."
WRONG_EMAIL = "This invitation was sent to a different email address."


@dataclass(frozen=True, slots=True)
class Invitation:
    id: UUID
    organization_id: UUID
    email: str
    role: OrgRole
    invited_by: UUID | None
    expires_at: datetime
    created_at: datetime


@dataclass(frozen=True, slots=True)
class InvitationPreview:
    organization_name: str
    email: str
    role: OrgRole
    expires_at: datetime


def _invitation(token: UserToken) -> Invitation:
    payload = token.payload
    invited_by = payload.get("invited_by")
    return Invitation(
        id=token.id,
        organization_id=UUID(str(payload["organization_id"])),
        email=str(payload["email"]),
        role=OrgRole(payload["role"]),
        invited_by=UUID(str(invited_by)) if invited_by else None,
        expires_at=token.expires_at,
        created_at=token.created_at,
    )


def _pending(org_id: UUID) -> Any:
    return select(UserToken).where(
        UserToken.purpose == TokenPurpose.ORG_INVITE.value,
        UserToken.payload["organization_id"].astext == str(org_id),
        UserToken.used_at.is_(None),
        UserToken.expires_at > now_utc(),
    )


async def create_invitation(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    email: str,
    role: OrgRole,
    app_base_url: str,
    meta: RequestMeta,
) -> tuple[Invitation, Email]:
    org, actor_role = await require_org(session, user_id, org_id, OrgPermission.MANAGE_MEMBERS)
    if not can_assign_org_role(actor_role, None, role):
        raise forbidden("Only owners can invite owners or admins")
    address = email.strip().lower()
    invitee = await session.scalar(
        select(User).where(User.email == address, User.deleted_at.is_(None))
    )
    if invitee is not None:
        existing = await session.get(OrganizationMember, (org_id, invitee.id))
        if existing is not None:
            raise conflict("This person is already a member of the organization")
    # A new invitation for the same address replaces the pending one.
    await session.execute(
        delete(UserToken).where(
            UserToken.id.in_(
                _pending(org_id)
                .where(UserToken.payload["email"].astext == address)
                .with_only_columns(UserToken.id)
            )
        )
    )
    token, raw = await tokens.issue(
        session,
        purpose=TokenPurpose.ORG_INVITE,
        user_id=invitee.id if invitee is not None else None,
        payload={
            "organization_id": str(org_id),
            "email": address,
            "role": role.value,
            "invited_by": str(user_id),
        },
    )
    inviter = await get_user(session, user_id)
    await audit.record(
        session,
        action="org.invite.create",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="invitation",
        target_id=token.id,
        details={"email": address, "role": role.value},
    )
    url = tokens.link(app_base_url, "/invite", raw)
    message = Email(
        to=address,
        subject=f"{inviter.display_name} invited you to {org.name} on AI Factory",
        text=(
            f"{inviter.display_name} invited you to join the organization {org.name} "
            f"on AI Factory as {role.value}.\n\n"
            f"Accept the invitation within 7 days:\n\n{url}\n\n"
            "If you did not expect this invitation, ignore this email.\n"
        ),
    )
    return _invitation(token), message


async def list_invitations(
    session: AsyncSession, *, user_id: UUID, org_id: UUID
) -> list[Invitation]:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_MEMBERS)
    rows = await session.scalars(_pending(org_id).order_by(UserToken.created_at.desc()))
    return [_invitation(token) for token in rows]


async def revoke_invitation(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, invitation_id: UUID, meta: RequestMeta
) -> None:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_MEMBERS)
    token = await session.scalar(_pending(org_id).where(UserToken.id == invitation_id))
    if token is None:
        raise not_found()
    invitation = _invitation(token)
    await session.delete(token)
    await session.flush()
    await audit.record(
        session,
        action="org.invite.revoke",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="invitation",
        target_id=invitation_id,
        details={"email": invitation.email, "role": invitation.role.value},
    )


async def _valid_invite(session: AsyncSession, raw_token: str, *, lock: bool) -> UserToken:
    token = await tokens.find_valid(
        session, purpose=TokenPurpose.ORG_INVITE, raw=raw_token, lock=lock
    )
    if token is None:
        raise field_error("token", INVALID_INVITE, "token_invalid")
    return token


async def _active_org(session: AsyncSession, org_id: UUID) -> Organization:
    org = await session.get(Organization, org_id)
    if org is None or org.deleted_at is not None:
        raise field_error("token", INVALID_INVITE, "token_invalid")
    return org


async def preview(session: AsyncSession, *, raw_token: str) -> InvitationPreview:
    """What an invitation link offers, for the accept / sign-up screen (no state change)."""
    invitation = _invitation(await _valid_invite(session, raw_token, lock=False))
    org = await _active_org(session, invitation.organization_id)
    return InvitationPreview(
        organization_name=org.name,
        email=invitation.email,
        role=invitation.role,
        expires_at=invitation.expires_at,
    )


async def _join(
    session: AsyncSession, *, token: UserToken, user: User, meta: RequestMeta
) -> Membership:
    invitation = _invitation(token)
    org = await _active_org(session, invitation.organization_id)
    await set_org(session, org.id)
    token.used_at = now_utc()
    if user.email_verified_at is None:
        user.email_verified_at = token.used_at  # the invitation reached this mailbox
    member = await session.get(OrganizationMember, (org.id, user.id))
    if member is None:
        member = OrganizationMember(
            organization_id=org.id,
            user_id=user.id,
            role=invitation.role.value,
            invited_by=invitation.invited_by,
        )
        session.add(member)
    await session.flush()
    await audit.record(
        session,
        action="org.invite.accept",
        meta=meta,
        actor_id=user.id,
        organization_id=org.id,
        target_type="invitation",
        target_id=token.id,
        details={"role": member.role},
    )
    return Membership(organization=org, role=OrgRole(member.role))


async def accept(
    session: AsyncSession, *, user_id: UUID, raw_token: str, meta: RequestMeta
) -> Membership:
    token = await _valid_invite(session, raw_token, lock=True)
    user = await get_user(session, user_id)
    if user.email.lower() != _invitation(token).email:
        raise problem(ProblemCode.FORBIDDEN, 403, WRONG_EMAIL)
    return await _join(session, token=token, user=user, meta=meta)


async def register_invited(
    session: AsyncSession,
    *,
    raw_token: str,
    email: str,
    password: str,
    display_name: str,
    meta: RequestMeta,
    policy: SessionPolicy,
) -> tuple[User, Membership, IssuedSession]:
    """Sign up from an invitation: verified email, member of the inviting org, no personal org."""
    token = await _valid_invite(session, raw_token, lock=True)
    if email.strip().lower() != _invitation(token).email:
        raise field_error("email", WRONG_EMAIL, "invite_email_mismatch")
    user = await create_user(
        session,
        email=email,
        password=password,
        display_name=display_name,
        meta=meta,
        email_verified=True,
    )
    membership = await _join(session, token=token, user=user, meta=meta)
    user.default_organization_id = membership.organization.id
    issued = await issue_session(session, user.id, meta, policy)
    await session.flush()
    return user, membership, issued
