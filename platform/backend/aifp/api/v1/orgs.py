"""/api/v1/orgs: organizations and members (13 §2.2). Invitations arrive with the mailer."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Header, Request, Response, status
from pydantic import BaseModel, Field

from aifp.api.deps import (
    DbDep,
    MailerDep,
    MetaDep,
    PrincipalDep,
    SessionPrincipalDep,
    SettingsDep,
    mail_allowed,
    send_later,
)
from aifp.api.etag import etag_for, require_if_match
from aifp.api.v1.schemas import (
    Email as EmailField,
)
from aifp.api.v1.schemas import (
    Name,
    OrgWithRole,
    Page,
    RequestModel,
    ResponseModel,
    Timestamp,
    UserRef,
    org_with_role,
)
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, problem
from aifp.iam import invitations, service
from aifp.iam.models import Organization
from aifp.iam.policy import OrgPermission, OrgRole
from aifp.orchestrator import lifecycle

router = APIRouter(prefix="/orgs", tags=["organizations"])


class OrgSettings(RequestModel):
    """Editable organization settings (13 §2.2); other keys are owned by later phases."""

    require_plan_approval: bool | None = None
    allowed_providers: list[str] | None = None
    default_project_budget_usd: Annotated[str, Field(pattern=r"^\d{1,9}(\.\d{1,6})?$")] | None = (
        None
    )
    data_retention_days: Annotated[int, Field(ge=1, le=3650)] | None = None


class OrgCreate(RequestModel):
    name: Name


class OrgPatch(RequestModel):
    name: Name | None = None
    settings: OrgSettings | None = None


class OrgOut(ResponseModel):
    id: UUID
    name: str
    slug: str
    settings: dict[str, object]
    my_role: OrgRole
    created_at: Timestamp
    updated_at: Timestamp


class MemberOut(BaseModel):
    user: UserRef
    role: OrgRole
    joined_at: Timestamp


class RoleIn(RequestModel):
    role: OrgRole


def _org_out(org: Organization, role: OrgRole) -> OrgOut:
    return OrgOut(
        id=org.id,
        name=org.name,
        slug=org.slug,
        settings=org.settings,
        my_role=role,
        created_at=org.created_at,
        updated_at=org.updated_at,
    )


@router.get("", response_model=Page[OrgWithRole])
async def list_orgs(db: DbDep, principal: PrincipalDep) -> Page[OrgWithRole]:
    async with tenant_transaction(db, user_id=principal.user_id):
        items = [
            org_with_role(m.organization, m.role)
            for m in await service.memberships(db, principal.user_id)
        ]
    return Page(items=items)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=OrgWithRole)
async def create_org(
    body: OrgCreate, db: DbDep, principal: SessionPrincipalDep, meta: MetaDep
) -> OrgWithRole:
    async with tenant_transaction(db, user_id=principal.user_id):
        membership = await service.create_organization(
            db, user_id=principal.user_id, name=body.name, meta=meta
        )
        return org_with_role(membership.organization, membership.role)


@router.get("/{org_id}", response_model=OrgOut)
async def get_org(org_id: UUID, response: Response, db: DbDep, principal: PrincipalDep) -> OrgOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        org, role = await service.require_org(db, principal.user_id, org_id, OrgPermission.VIEW)
        response.headers["ETag"] = etag_for(org.id, org.updated_at)
        return _org_out(org, role)


@router.patch("/{org_id}", response_model=OrgOut)
async def update_org(
    org_id: UUID,
    body: OrgPatch,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    if_match: Annotated[str | None, Header()] = None,
) -> OrgOut:
    changes: dict[str, object] = {}
    if body.name is not None:
        changes["name"] = body.name
    if body.settings is not None:
        changes["settings"] = body.settings.model_dump(exclude_none=True)
    async with tenant_transaction(db, user_id=principal.user_id):
        org, role = await service.require_org(
            db, principal.user_id, org_id, OrgPermission.MANAGE_SETTINGS
        )
        require_if_match(if_match, etag_for(org.id, org.updated_at))
        org = await service.update_organization(
            db, user_id=principal.user_id, org_id=org_id, changes=changes, meta=meta
        )
        response.headers["ETag"] = etag_for(org.id, org.updated_at)
        return _org_out(org, role)


class OrgDeletedOut(BaseModel):
    id: UUID
    deleted_at: Timestamp
    restorable_until: Timestamp
    projects: int
    runs_cancelled: int
    previews_stopped: int


@router.delete("/{org_id}", status_code=status.HTTP_202_ACCEPTED, response_model=OrgDeletedOut)
async def delete_org(
    org_id: UUID,
    request: Request,
    background: BackgroundTasks,
    db: DbDep,
    principal: SessionPrincipalDep,
    meta: MetaDep,
) -> OrgDeletedOut:
    """Delete the organization (owner, browser session only; 05 §11 step 4). Its runs are
    cancelled and previews stopped at once; nobody reaches it any more. A platform admin can
    restore it until ``restorable_until``; then it is purged."""
    async with tenant_transaction(db, user_id=principal.user_id):
        done = await lifecycle.delete_organization(
            db, user_id=principal.user_id, org_id=org_id, meta=meta
        )
    # Every member is told by email, after the response; without a mail backend, nobody is.
    mailer = request.app.state.mailer
    if mailer is not None:
        for email in done["emails"]:
            send_later(background, mailer, email)
    deleted_at = done["deleted_at"]
    return OrgDeletedOut(
        id=org_id,
        deleted_at=deleted_at,
        restorable_until=deleted_at + service.ORG_RESTORE_WINDOW,
        projects=done["projects"],
        runs_cancelled=done["runs_cancelled"],
        previews_stopped=done["previews_stopped"],
    )


@router.get("/{org_id}/members", response_model=Page[MemberOut])
async def list_members(org_id: UUID, db: DbDep, principal: PrincipalDep) -> Page[MemberOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        rows = await service.list_members(db, user_id=principal.user_id, org_id=org_id)
        items = [
            MemberOut(
                user=UserRef.model_validate(user),
                role=OrgRole(member.role),
                joined_at=member.joined_at,
            )
            for user, member in rows
        ]
    return Page(items=items)


class InvitationIn(RequestModel):
    email: EmailField
    role: OrgRole = OrgRole.MEMBER


class InvitationOut(ResponseModel):
    id: UUID
    email: str
    role: OrgRole
    invited_by: UUID | None
    expires_at: Timestamp
    created_at: Timestamp


def _invitation_out(invitation: invitations.Invitation) -> InvitationOut:
    return InvitationOut(
        id=invitation.id,
        email=invitation.email,
        role=invitation.role,
        invited_by=invitation.invited_by,
        expires_at=invitation.expires_at,
        created_at=invitation.created_at,
    )


@router.post(
    "/{org_id}/invitations", status_code=status.HTTP_201_CREATED, response_model=InvitationOut
)
async def create_invitation(
    org_id: UUID,
    body: InvitationIn,
    request: Request,
    background: BackgroundTasks,
    db: DbDep,
    settings: SettingsDep,
    mailer: MailerDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> InvitationOut:
    """Email a single-use, 7-day link. A new invitation replaces a pending one for the address."""
    async with tenant_transaction(db, user_id=principal.user_id):
        invitation, email = await invitations.create_invitation(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            email=body.email,
            role=body.role,
            app_base_url=settings.app_base_url,
            meta=meta,
        )
        if not mail_allowed(request, f"invite:{org_id}:{invitation.email}"):
            raise problem(
                ProblemCode.RATE_LIMITED,
                429,
                "Too many invitations to this address. Try again later.",
                headers={"Retry-After": "3600"},
            )
    send_later(background, mailer, email)
    return _invitation_out(invitation)


@router.get("/{org_id}/invitations", response_model=Page[InvitationOut])
async def list_invitations(org_id: UUID, db: DbDep, principal: PrincipalDep) -> Page[InvitationOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        pending = await invitations.list_invitations(db, user_id=principal.user_id, org_id=org_id)
    return Page(items=[_invitation_out(i) for i in pending])


@router.delete("/{org_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    org_id: UUID, invitation_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await invitations.revoke_invitation(
            db, user_id=principal.user_id, org_id=org_id, invitation_id=invitation_id, meta=meta
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{org_id}/members/{user_id}", response_model=MemberOut)
async def change_member_role(
    org_id: UUID, user_id: UUID, body: RoleIn, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> MemberOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        member = await service.change_member_role(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            member_id=user_id,
            new_role=body.role,
            meta=meta,
        )
        user = await service.get_user(db, user_id)
        return MemberOut(
            user=UserRef.model_validate(user), role=OrgRole(member.role), joined_at=member.joined_at
        )


@router.delete("/{org_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    org_id: UUID, user_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await service.remove_member(
            db, user_id=principal.user_id, org_id=org_id, member_id=user_id, meta=meta
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
