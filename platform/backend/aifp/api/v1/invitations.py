"""/api/v1/invitations: look up and accept an organization invitation (13 §2.2).

The token travels in the request body, never in a URL. ``lookup`` is public so the sign-up
screen can show which organization a link is for; it changes nothing.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import Field

from aifp.api.deps import DbDep, MetaDep, OriginDep, RateLimitDep, SessionPrincipalDep
from aifp.api.v1.schemas import OrgWithRole, RequestModel, ResponseModel, Timestamp, org_with_role
from aifp.core.db import tenant_transaction
from aifp.iam import invitations
from aifp.iam.policy import OrgRole

router = APIRouter(prefix="/invitations", tags=["organizations"])


class InvitationTokenIn(RequestModel):
    token: str = Field(min_length=16, max_length=128)


class InvitationPreviewOut(ResponseModel):
    organization_name: str
    email: str
    role: OrgRole
    expires_at: Timestamp


@router.post("/lookup", response_model=InvitationPreviewOut)
async def lookup(
    body: InvitationTokenIn, db: DbDep, _origin: OriginDep, _limit: RateLimitDep
) -> InvitationPreviewOut:
    async with tenant_transaction(db, user_id=None):
        found = await invitations.preview(db, raw_token=body.token)
    return InvitationPreviewOut(
        organization_name=found.organization_name,
        email=found.email,
        role=found.role,
        expires_at=found.expires_at,
    )


@router.post("/accept", response_model=OrgWithRole)
async def accept(
    body: InvitationTokenIn, db: DbDep, principal: SessionPrincipalDep, meta: MetaDep
) -> OrgWithRole:
    async with tenant_transaction(db, user_id=principal.user_id):
        membership = await invitations.accept(
            db, user_id=principal.user_id, raw_token=body.token, meta=meta
        )
        return org_with_role(membership.organization, membership.role)
