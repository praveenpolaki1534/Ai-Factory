"""/api/v1/auth: registration, login, sessions, CSRF, profile (13 §2.1)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Request, Response, status
from pydantic import BaseModel, Field, IPvAnyAddress

from aifp.api.deps import (
    DbDep,
    MailerDep,
    MetaDep,
    OriginDep,
    PolicyDep,
    RateLimitDep,
    SessionPrincipalDep,
    SettingsDep,
    clear_session_cookies,
    mail_allowed,
    send_detached,
    send_later,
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
from aifp.core.errors import ProblemCode, problem
from aifp.iam import invitations, recovery, service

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


class TokenIn(RequestModel):
    token: str = Field(min_length=16, max_length=128)


class ForgotIn(RequestModel):
    email: Email


class ResetIn(RequestModel):
    token: str = Field(min_length=16, max_length=128)
    new_password: str = Field(min_length=1, max_length=1024)


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=RegisterOut)
async def register(
    body: RegisterIn,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    db: DbDep,
    settings: SettingsDep,
    policy: PolicyDep,
    meta: MetaDep,
    _origin: OriginDep,
    _limit: RateLimitDep,
) -> RegisterOut:
    """Open sign-up (``AIFP_ALLOW_SIGNUP``) or sign-up from an invitation (always allowed)."""
    if body.invite_token is None and not settings.allow_signup:
        raise problem(ProblemCode.FORBIDDEN, 403, "Self-service sign-up is disabled")
    verification = None
    async with tenant_transaction(db, user_id=None):
        if body.invite_token is not None:
            user, membership, issued = await invitations.register_invited(
                db,
                raw_token=body.invite_token,
                email=body.email,
                password=body.password,
                display_name=body.display_name,
                meta=meta,
                policy=policy,
            )
        else:
            user, membership, issued = await service.register(
                db,
                email=body.email,
                password=body.password,
                display_name=body.display_name,
                organization_name=body.organization_name,
                meta=meta,
                policy=policy,
            )
            if request.app.state.mailer is not None:
                verification = await recovery.verification_email(
                    db, user=user, app_base_url=settings.app_base_url
                )
        result_user = user_out(user)
        org = org_with_role(membership.organization, membership.role)
    if verification is not None:
        send_later(background, request.app.state.mailer, verification)
    token = set_session_cookies(response, settings, issued)
    return RegisterOut(user=result_user, organization=org, csrf_token=token)


@router.post("/password/forgot", status_code=status.HTTP_204_NO_CONTENT)
async def forgot_password(
    body: ForgotIn,
    request: Request,
    background: BackgroundTasks,
    db: DbDep,
    settings: SettingsDep,
    mailer: MailerDep,
    meta: MetaDep,
    _origin: OriginDep,
    _limit: RateLimitDep,
) -> Response:
    """Always 204, for known and unknown addresses alike (no account enumeration)."""
    if mail_allowed(request, f"reset:{body.email.strip().lower()}"):
        async with tenant_transaction(db, user_id=None):
            email = await recovery.request_password_reset(
                db, email=body.email, app_base_url=settings.app_base_url, meta=meta
            )
        if email is not None:
            send_later(background, mailer, email)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/password/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    body: ResetIn, db: DbDep, meta: MetaDep, _origin: OriginDep, _limit: RateLimitDep
) -> Response:
    """Set a new password from an emailed link. Every session of the account is revoked."""
    async with tenant_transaction(db, user_id=None):
        await recovery.reset_password(
            db, raw_token=body.token, new_password=body.new_password, meta=meta
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/email/verify", status_code=status.HTTP_204_NO_CONTENT)
async def verify_email(
    body: TokenIn, db: DbDep, meta: MetaDep, _origin: OriginDep, _limit: RateLimitDep
) -> Response:
    async with tenant_transaction(db, user_id=None):
        await recovery.verify_email(db, raw_token=body.token, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/email/verify/send", status_code=status.HTTP_204_NO_CONTENT)
async def send_verification(
    request: Request,
    background: BackgroundTasks,
    db: DbDep,
    settings: SettingsDep,
    mailer: MailerDep,
    principal: SessionPrincipalDep,
) -> Response:
    """Send a new verification link (older links stop working). No-op when already verified."""
    async with tenant_transaction(db, user_id=principal.user_id):
        user = await service.get_user(db, principal.user_id)
        if user.email_verified_at is not None:
            return Response(status_code=status.HTTP_204_NO_CONTENT)
        if not mail_allowed(request, f"verify:{user.id}"):
            raise problem(
                ProblemCode.RATE_LIMITED,
                429,
                "Too many verification emails. Try again later.",
                headers={"Retry-After": "3600"},
            )
        email = await recovery.verification_email(db, user=user, app_base_url=settings.app_base_url)
    send_later(background, mailer, email)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/login", response_model=SessionOut)
async def login(
    body: LoginIn,
    request: Request,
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
    if outcome.notice is not None and request.app.state.mailer is not None:
        # This path ends in an error response, which skips BackgroundTasks.
        send_detached(request, request.app.state.mailer, outcome.notice)
    if outcome.error is not None or outcome.session is None:
        assert outcome.error is not None
        raise outcome.error
    token = set_session_cookies(response, settings, outcome.session)
    return SessionOut(user=user, organizations=orgs, csrf_token=token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    principal: SessionPrincipalDep,
    meta: MetaDep,
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await service.logout(db, principal, meta)
    response.status_code = status.HTTP_204_NO_CONTENT
    clear_session_cookies(response, settings)
    return response


@router.get("/me", response_model=MeOut)
async def me(db: DbDep, principal: SessionPrincipalDep) -> MeOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        user = await service.get_user(db, principal.user_id)
        orgs = await service.memberships(db, principal.user_id)
        return MeOut(
            user=user_out(user), organizations=[org_with_role(m.organization, m.role) for m in orgs]
        )


@router.patch("/me", response_model=UserOut)
async def update_me(
    body: MePatch, db: DbDep, principal: SessionPrincipalDep, meta: MetaDep
) -> UserOut:
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    async with tenant_transaction(db, user_id=principal.user_id):
        user = await service.update_me(db, principal=principal, changes=changes, meta=meta)
        return user_out(user)


@router.get("/csrf", response_model=CsrfOut)
async def csrf(
    response: Response, settings: SettingsDep, principal: SessionPrincipalDep
) -> CsrfOut:
    return CsrfOut(csrf_token=set_csrf_cookie(response, settings, principal))


@router.get("/sessions", response_model=SessionList)
async def sessions(db: DbDep, principal: SessionPrincipalDep) -> SessionList:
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
    principal: SessionPrincipalDep,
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
    principal: SessionPrincipalDep,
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
