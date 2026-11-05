"""/api/v1/auth/tokens: personal API tokens (13 §2.3, 09 SC-03, FR-IAM-07).

Creating a token needs a browser session: a token cannot mint tokens. Listing and revoking also
accept a token, limited to its own organization, so a CI job can revoke the token it runs with.
The plain token appears once, in the creation response (``Cache-Control: no-store``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field

from aifp.api.deps import DbDep, MetaDep, PrincipalDep, SessionPrincipalDep
from aifp.api.v1.schemas import Page, RequestModel, Timestamp
from aifp.core.db import tenant_transaction
from aifp.iam import api_tokens
from aifp.iam.models import ApiToken, Organization
from aifp.iam.policy import TokenScope
from aifp.iam.service import now_utc

router = APIRouter(prefix="/auth/tokens", tags=["auth"])


class TokenCreateIn(RequestModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    organization_id: UUID
    scopes: Annotated[list[TokenScope], Field(min_length=1, max_length=3)]
    expires_in_days: Annotated[int, Field(ge=1, le=api_tokens.MAX_LIFETIME_DAYS)] = 30


class TokenOrg(BaseModel):
    id: UUID
    name: str
    slug: str


class ApiTokenOut(BaseModel):
    id: UUID
    name: str
    token_prefix: str
    scopes: list[TokenScope]
    organization: TokenOrg
    expires_at: Timestamp
    expired: bool
    last_used_at: Timestamp | None
    last_used_ip: str | None
    created_at: Timestamp


class ApiTokenCreated(ApiTokenOut):
    token: str = Field(description="The plain token. Shown once; store it now.")


def _out(token: ApiToken, org: Organization, now: datetime) -> ApiTokenOut:
    return ApiTokenOut(
        id=token.id,
        name=token.name,
        token_prefix=token.token_prefix,
        scopes=[TokenScope(s) for s in token.scopes],
        organization=TokenOrg(id=org.id, name=org.name, slug=org.slug),
        expires_at=token.expires_at,
        expired=token.expires_at <= now,
        last_used_at=token.last_used_at,
        last_used_ip=str(token.last_used_ip) if token.last_used_ip is not None else None,
        created_at=token.created_at,
    )


@router.get("", response_model=Page[ApiTokenOut])
async def list_tokens(db: DbDep, principal: PrincipalDep) -> Page[ApiTokenOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        rows = await api_tokens.list_tokens(db, user_id=principal.user_id)
    now = now_utc()
    return Page(items=[_out(row.token, row.organization, now) for row in rows])


@router.post("", status_code=status.HTTP_201_CREATED, response_model=ApiTokenCreated)
async def create_token(
    body: TokenCreateIn,
    response: Response,
    db: DbDep,
    principal: SessionPrincipalDep,
    meta: MetaDep,
) -> ApiTokenCreated:
    async with tenant_transaction(db, user_id=principal.user_id):
        created = await api_tokens.create_token(
            db,
            user_id=principal.user_id,
            org_id=body.organization_id,
            name=body.name,
            scopes=body.scopes,
            expires_in_days=body.expires_in_days,
            meta=meta,
        )
    response.headers["Cache-Control"] = "no-store"
    listed = _out(created.token, created.organization, now_utc())
    return ApiTokenCreated(**listed.model_dump(), token=created.plain)


@router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_token(
    token_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await api_tokens.revoke_token(db, user_id=principal.user_id, token_id=token_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
