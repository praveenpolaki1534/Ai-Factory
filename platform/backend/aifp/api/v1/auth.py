"""/api/v1/auth: registration, login, sessions, CSRF, profile (13 §2.1)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field, IPvAnyAddress

from aifp.api.deps import (
    DbDep,
    MetaDep,
    OriginDep,
    PolicyDep,
    PrincipalDep,
    RateLimitDep,
    SettingsDep,
    clear_session_cookies,
    set_csrf_cookie,
    set_session_cookies,
)
from aifp.api.v1.schemas import (
    Email,
    Name,
    OrgWithRole,
    RequestModel,
    ResponseModel,
    Timestamp,
    UserOut,
    org_with_role,
    user_out,
)
from aifp.core.db import set_context, tenant_transaction
from aifp.core.errors import ProblemCode, field_error, problem
from aifp.iam import service

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterIn(RequestModel):
    email: Email
    password: str = Field(min_length=1, max_length=1024)
    display_name: Name
    organization_name: Name | None = None
    invite_token: str | None = None


class RegisterOut(BaseModel):
    user: UserOut
    organization: OrgWithRole
    csrf_token: str


class LoginIn(RequestModel):
    email: Email
    password: str = Field(min_length=1, max_length=1024)


class SessionOut(BaseModel):
    user: UserOut
    organizations: list[OrgWithRole]
    csrf_token: str


class MeOut(BaseModel):
    user: UserOut
    organizations: list[OrgWithRole]


class MePatch(RequestModel):
    display_name: Name | None = None
    settings: dict[str, Any] | None = None


class CsrfOut(BaseModel):
    csrf_token: str


class SessionInfo(ResponseModel):
    id: UUID
    ip: IPvAnyAddress | None
    user_agent: str | None
    created_at: Timestamp
    last_seen_at: Timestamp
    current: bool = False


class SessionList(BaseModel):
    items: list[SessionInfo]


class PasswordChangeIn(RequestModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=RegisterOut)
async def register(
    body: RegisterIn,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    policy: PolicyDep,
    meta: MetaDep,
    _origin: OriginDep,
    _limit: RateLimitDep,
) -> RegisterOut:
    if body.invite_token is not None:
        raise field_error("invite_token", "Invitations are not available yet", "not_supported")
    if not settings.allow_signup:
        raise problem(ProblemCode.FORBIDDEN, 403, "Self-service sign-up is disabled")
    async with tenant_transaction(db, user_id=None):
        user, membership, issued = await service.register(
            db,
            email=body.email,
            password=body.password,
            display_name=body.display_name,
            organization_name=body.organization_name,
            meta=meta,
            policy=policy,
        )
        result_user = user_out(user)
        org = org_with_role(membership.organization, membership.role)
    token = set_session_cookies(response, settings, issued)
    return RegisterOut(user=result_user, organization=org, csrf_token=token)


@router.post("/login", response_model=SessionOut)
async def login(
    body: LoginIn,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    policy: PolicyDep,
    meta: MetaDep,
    _origin: OriginDep,
    _limit: RateLimitDep,
) -> SessionOut:
    async with tenant_transaction(db, user_id=None):
        outcome = await service.login(
            db, email=body.email, password=body.password, meta=meta, policy=policy
        )
        if outcome.user is not None:
            # Own memberships become readable once app.user_id is set (own_memberships_read).
            await set_context(db, user_id=outcome.user.id, org_id=None)
            memberships = await service.memberships(db, outcome.user.id)
            orgs = [org_with_role(m.organization, m.role) for m in memberships]
            user = user_out(outcome.user)
    # Failure side effects (counter, lockout, audit row) are committed before responding.
    if outcome.error is not None or outcome.session is None:
        assert outcome.error is not None
        raise outcome.error
    token = set_session_cookies(response, settings, outcome.session)
    return SessionOut(user=user, organizations=orgs, csrf_token=token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response, db: DbDep, settings: SettingsDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await service.logout(db, principal, meta)
    response.status_code = status.HTTP_204_NO_CONTENT
    clear_session_cookies(response, settings)
    return response


@router.get("/me", response_model=MeOut)
async def me(db: DbDep, principal: PrincipalDep) -> MeOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        user = await service.get_user(db, principal.user_id)
        orgs = await service.memberships(db, principal.user_id)
        return MeOut(
            user=user_out(user), organizations=[org_with_role(m.organization, m.role) for m in orgs]
        )


@router.patch("/me", response_model=UserOut)
async def update_me(body: MePatch, db: DbDep, principal: PrincipalDep, meta: MetaDep) -> UserOut:
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    async with tenant_transaction(db, user_id=principal.user_id):
        user = await service.update_me(db, principal=principal, changes=changes, meta=meta)
        return user_out(user)


@router.get("/csrf", response_model=CsrfOut)
async def csrf(response: Response, settings: SettingsDep, principal: PrincipalDep) -> CsrfOut:
    return CsrfOut(csrf_token=set_csrf_cookie(response, settings, principal))


@router.get("/sessions", response_model=SessionList)
async def sessions(db: DbDep, principal: PrincipalDep) -> SessionList:
    async with tenant_transaction(db, user_id=principal.user_id):
        rows = await service.list_sessions(db, principal.user_id)
        items = [
            SessionInfo.model_validate(row).model_copy(
                update={"current": row.id == principal.session_id}
            )
            for row in rows
        ]
    return SessionList(items=items)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: UUID,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await service.revoke_session(db, principal=principal, session_id=session_id, meta=meta)
    response.status_code = status.HTTP_204_NO_CONTENT
    if session_id == principal.session_id:
        clear_session_cookies(response, settings)
    return response


@router.post("/password/change", response_model=CsrfOut)
async def change_password(
    body: PasswordChangeIn,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    policy: PolicyDep,
    principal: PrincipalDep,
    meta: MetaDep,
    _limit: RateLimitDep,
) -> CsrfOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        issued = await service.change_password(
            db,
            principal=principal,
            current_password=body.current_password,
            new_password=body.new_password,
            meta=meta,
            policy=policy,
        )
    return CsrfOut(csrf_token=set_session_cookies(response, settings, issued))
