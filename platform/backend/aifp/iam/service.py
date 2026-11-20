"""Identity service: accounts, sessions, organizations and memberships (13 §2.1-2.2, 09 SC-01..08).

All functions run inside the caller's tenant transaction (``aifp.core.db.tenant_transaction``).
Functions that must persist side effects on failure (login: failure counter, lockout, audit row)
return an outcome instead of raising, so the caller can commit before responding with an error.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.db import set_org
from aifp.core.errors import (
    ProblemCode,
    ProblemError,
    conflict,
    field_error,
    forbidden,
    not_found,
    problem,
)
from aifp.core.ids import uuid7
from aifp.core.mailer import Email
from aifp.core.security import (
    PasswordPolicyError,
    check_password_policy,
    hash_password,
    hash_token,
    new_token,
    verify_password,
)
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.grants import TokenGrant, grant_for, scope_for
from aifp.iam.models import ApiToken, Organization, OrganizationMember, User, UserSession
from aifp.iam.policy import (
    OrgPermission,
    OrgRole,
    can_assign_org_role,
    cap_org_role,
    org_can,
)

LOCKOUT_THRESHOLD = 5  # failed logins (13 §1.9)
LOCKOUT_DURATION = timedelta(minutes=15)
SESSION_TOUCH_INTERVAL = timedelta(seconds=60)  # limit last_seen writes
# A deleted organization can be restored for 30 days, then it is purged (05 §11 step 4).
ORG_RESTORE_WINDOW = timedelta(days=30)

_SLUG_INVALID = re.compile(r"[^a-z0-9]+")
_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_MAX_SLUG_ATTEMPTS = 50


@dataclass(frozen=True, slots=True)
class SessionPolicy:
    idle_timeout: timedelta
    absolute_timeout: timedelta


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """A new browser session. ``raw_token`` goes into the cookie and is never stored."""

    session_id: UUID
    raw_token: str
    absolute_expires_at: datetime


@dataclass(frozen=True, slots=True)
class SessionPrincipal:
    """A caller authenticated by a browser session cookie."""

    user_id: UUID
    session_id: UUID
    is_platform_admin: bool


@dataclass(frozen=True, slots=True)
class Principal:
    """The caller of a route that accepts a browser session or a personal API token.

    With a token, ``grant`` holds its organization and scope (also bound to the request's DB
    session, :mod:`aifp.iam.grants`) and platform-admin rights are never granted.
    """

    user_id: UUID
    is_platform_admin: bool
    session_id: UUID | None = None
    grant: TokenGrant | None = None


@dataclass(frozen=True, slots=True)
class Membership:
    organization: Organization
    role: OrgRole


@dataclass(frozen=True, slots=True)
class LoginOutcome:
    user: User | None
    session: IssuedSession | None
    error: ProblemError | None
    notice: Email | None = None  # lockout notification to send after the response


def _lockout_notice(user: User) -> Email:
    minutes = int(LOCKOUT_DURATION.total_seconds() // 60)
    return Email(
        to=user.email,
        subject="Your AI Factory account was temporarily locked",
        text=(
            f"Hello {user.display_name},\n\n"
            f"There were {LOCKOUT_THRESHOLD} failed sign-in attempts on your AI Factory account, "
            f"so sign-in is blocked for {minutes} minutes.\n\n"
            "If this was you, wait and try again. If it was not, reset your password from the "
            'sign-in page ("Forgot your password?").\n'
        ),
    )


def now_utc() -> datetime:
    return datetime.now(UTC)


def slugify(value: str, fallback: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    slug = _SLUG_INVALID.sub("-", ascii_value.lower()).strip("-")[:56].strip("-")
    return slug if _SLUG_PATTERN.fullmatch(slug) else fallback


def _password_or_422(password: str, field_name: str = "password") -> str:
    try:
        return check_password_policy(password)
    except PasswordPolicyError as exc:
        raise field_error(field_name, str(exc), "password_policy") from exc


async def _unique_org_slug(session: AsyncSession, name: str) -> str:
    base = slugify(name, "org")
    for attempt in range(_MAX_SLUG_ATTEMPTS):
        candidate = base if attempt == 0 else f"{base}-{attempt + 1}"
        taken = await session.scalar(
            select(func.count())
            .select_from(Organization)
            .where(Organization.slug == candidate, Organization.deleted_at.is_(None))
        )
        if not taken:
            return candidate
    return f"{base}-{uuid7().hex[-8:]}"


async def _issue_session(
    session: AsyncSession, user_id: UUID, meta: RequestMeta, policy: SessionPolicy
) -> IssuedSession:
    raw, digest = new_token()
    now = now_utc()
    absolute = now + policy.absolute_timeout
    row = UserSession(
        id=uuid7(),
        user_id=user_id,
        token_hash=digest,
        ip=ip_address(meta.ip) if meta.ip else None,
        user_agent=meta.user_agent[:512] if meta.user_agent else None,
        created_at=now,
        last_seen_at=now,
        idle_expires_at=min(now + policy.idle_timeout, absolute),
        absolute_expires_at=absolute,
    )
    session.add(row)
    await session.flush()
    return IssuedSession(session_id=row.id, raw_token=raw, absolute_expires_at=absolute)


async def _revoke_sessions(
    session: AsyncSession, user_id: UUID, *, except_id: UUID | None = None
) -> None:
    statement = (
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now_utc())
    )
    if except_id is not None:
        statement = statement.where(UserSession.id != except_id)
    await session.execute(statement)


# --- organizations ---------------------------------------------------------------------------


async def create_organization(
    session: AsyncSession, *, user_id: UUID, name: str, meta: RequestMeta
) -> Membership:
    org = Organization(
        id=uuid7(), name=name, slug=await _unique_org_slug(session, name), created_by=user_id
    )
    session.add(org)
    await session.flush()
    await set_org(session, org.id)  # membership rows are written under the new org's context
    session.add(OrganizationMember(organization_id=org.id, user_id=user_id, role=OrgRole.OWNER))
    await session.flush()
    await audit.record(
        session,
        action="org.create",
        meta=meta,
        actor_id=user_id,
        organization_id=org.id,
        target_type="organization",
        target_id=org.id,
        details={"name": name, "slug": org.slug},
    )
    return Membership(organization=org, role=OrgRole.OWNER)


async def memberships(session: AsyncSession, user_id: UUID) -> list[Membership]:
    """The user's organizations; with an API token only the token's, at the capped role."""
    query = (
        select(Organization, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(OrganizationMember.user_id == user_id, Organization.deleted_at.is_(None))
        .order_by(Organization.name, Organization.id)
    )
    grant = grant_for(session, user_id)
    if grant is not None:
        query = query.where(Organization.id == grant.organization_id)
    scope = grant.scope if grant is not None else None
    result: list[Membership] = []
    for org, role in await session.execute(query):
        capped = cap_org_role(OrgRole(role), scope)
        assert capped is not None
        result.append(Membership(organization=org, role=capped))
    return result


async def membership_role(session: AsyncSession, user_id: UUID, org_id: UUID) -> OrgRole | None:
    """The stored membership role, uncapped. An API token hides every other organization.

    Only for deriving project roles (which apply the scope cap themselves, 13 §1.3); permission
    checks on the organization use :func:`org_role`.
    """
    grant = grant_for(session, user_id)
    if grant is not None and grant.organization_id != org_id:
        return None
    role = await session.scalar(
        select(OrganizationMember.role)
        .join(Organization, Organization.id == OrganizationMember.organization_id)
        .where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == user_id,
            Organization.deleted_at.is_(None),
        )
    )
    return OrgRole(role) if role else None


async def org_role(session: AsyncSession, user_id: UUID, org_id: UUID) -> OrgRole | None:
    """The role the user acts with in the organization: capped by an API token's scope."""
    role = await membership_role(session, user_id, org_id)
    return cap_org_role(role, scope_for(session, user_id))


async def require_org(
    session: AsyncSession, user_id: UUID, org_id: UUID, permission: OrgPermission
) -> tuple[Organization, OrgRole]:
    """Select the org context and check a permission. Non-members get 404, members 403."""
    role = await org_role(session, user_id, org_id)
    if role is None:
        raise not_found()
    await set_org(session, org_id)
    if not org_can(role, permission):
        raise forbidden()
    org = await session.get(Organization, org_id)
    if org is None:
        raise not_found()
    return org, role


async def update_organization(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> Organization:
    org, _ = await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    if "name" in changes:
        org.name = changes["name"]
    if "settings" in changes:
        org.settings = {**org.settings, **changes["settings"]}
    await session.flush()
    await audit.record(
        session,
        action="org.update",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="organization",
        target_id=org_id,
        details={"fields": sorted(changes)},
    )
    await session.refresh(org)
    return org


async def list_members(
    session: AsyncSession, *, user_id: UUID, org_id: UUID
) -> list[tuple[User, OrganizationMember]]:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    rows = await session.execute(
        select(User, OrganizationMember)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(OrganizationMember.organization_id == org_id)
        .order_by(User.display_name, User.id)
    )
    return list(rows)


async def _member(session: AsyncSession, org_id: UUID, member_id: UUID) -> OrganizationMember:
    member = await session.get(OrganizationMember, (org_id, member_id))
    if member is None:
        raise not_found()
    return member


async def _owner_count(session: AsyncSession, org_id: UUID) -> int:
    count = await session.scalar(
        select(func.count())
        .select_from(OrganizationMember)
        .where(
            OrganizationMember.organization_id == org_id, OrganizationMember.role == OrgRole.OWNER
        )
    )
    return int(count or 0)


async def change_member_role(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    member_id: UUID,
    new_role: OrgRole,
    meta: RequestMeta,
) -> OrganizationMember:
    _, actor_role = await require_org(session, user_id, org_id, OrgPermission.MANAGE_MEMBERS)
    member = await _member(session, org_id, member_id)
    current = OrgRole(member.role)
    if not can_assign_org_role(actor_role, current, new_role):
        await audit.record(
            session,
            action="org.member.update",
            meta=meta,
            actor_id=user_id,
            organization_id=org_id,
            target_type="user",
            target_id=member_id,
            outcome="denied",
            details={"from": current, "to": new_role},
        )
        raise forbidden("Only owners can grant or revoke the owner and admin roles")
    if (
        current is OrgRole.OWNER
        and new_role is not OrgRole.OWNER
        and await _owner_count(session, org_id) <= 1
    ):
        raise conflict("An organization must keep at least one owner")
    member.role = new_role
    await session.flush()
    await audit.record(
        session,
        action="org.member.update",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="user",
        target_id=member_id,
        details={"from": current, "to": new_role},
    )
    return member


async def remove_member(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, member_id: UUID, meta: RequestMeta
) -> None:
    role = await org_role(session, user_id, org_id)
    if role is None:
        raise not_found()
    await set_org(session, org_id)
    member = await _member(session, org_id, member_id)
    target_role = OrgRole(member.role)
    is_self = member_id == user_id
    if not is_self and not can_assign_org_role(role, target_role, None):
        raise forbidden()
    if target_role is OrgRole.OWNER and await _owner_count(session, org_id) <= 1:
        raise conflict("The last owner cannot be removed")
    await session.delete(member)
    # Personal API tokens for this organization stop working with the membership (SC-03).
    await session.execute(
        update(ApiToken)
        .where(
            ApiToken.organization_id == org_id,
            ApiToken.user_id == member_id,
            ApiToken.revoked_at.is_(None),
        )
        .values(revoked_at=now_utc())
    )
    await session.flush()
    await audit.record(
        session,
        action="org.member.remove",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="user",
        target_id=member_id,
        details={"role": target_role, "self": is_self},
    )


# --- accounts and sessions -------------------------------------------------------------------


async def create_user(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    display_name: str,
    meta: RequestMeta,
    email_verified: bool = False,
) -> User:
    normalized = _password_or_422(password)
    user = User(
        id=uuid7(),
        email=email.strip(),
        display_name=display_name.strip(),
        password_hash=hash_password(normalized),
        email_verified_at=now_utc() if email_verified else None,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise conflict("An account with this email already exists") from exc
    await audit.record(
        session,
        action="auth.register",
        meta=meta,
        actor_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    return user


async def issue_session(
    session: AsyncSession, user_id: UUID, meta: RequestMeta, policy: SessionPolicy
) -> IssuedSession:
    return await _issue_session(session, user_id, meta, policy)


async def register(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    display_name: str,
    organization_name: str | None,
    meta: RequestMeta,
    policy: SessionPolicy,
) -> tuple[User, Membership, IssuedSession]:
    user = await create_user(
        session, email=email, password=password, display_name=display_name, meta=meta
    )
    membership = await create_organization(
        session,
        user_id=user.id,
        name=(organization_name or f"{user.display_name}'s workspace").strip()[:120],
        meta=meta,
    )
    user.default_organization_id = membership.organization.id
    issued = await _issue_session(session, user.id, meta, policy)
    await session.flush()
    return user, membership, issued


async def login(
    session: AsyncSession,
    *,
    email: str,
    password: str,
    meta: RequestMeta,
    policy: SessionPolicy,
) -> LoginOutcome:
    now = now_utc()
    user = await session.scalar(
        select(User).where(User.email == email.strip(), User.deleted_at.is_(None))
    )
    if user is not None and user.locked_until is not None and user.locked_until > now:
        verify_password(None, password)  # same cost as a real attempt
        retry_after = int((user.locked_until - now).total_seconds()) + 1
        await audit.record(
            session,
            action="auth.login_failed",
            meta=meta,
            actor_id=user.id,
            target_type="user",
            target_id=user.id,
            outcome="denied",
            details={"reason": "locked"},
        )
        error = problem(
            ProblemCode.RATE_LIMITED,
            429,
            "Too many failed sign-in attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )
        return LoginOutcome(user=None, session=None, error=error)

    check = verify_password(user.password_hash if user else None, password)
    if user is None or not check.ok:
        notice = None
        if user is not None:
            user.failed_login_count += 1
            if user.failed_login_count >= LOCKOUT_THRESHOLD:
                user.locked_until = now + LOCKOUT_DURATION
                user.failed_login_count = 0
                notice = _lockout_notice(user)  # 09 SC-02: tell the owner
        await audit.record(
            session,
            action="auth.login_failed",
            meta=meta,
            actor_id=user.id if user else None,
            target_type="user" if user else None,
            target_id=user.id if user else None,
            outcome="failure",
            details={"reason": "invalid_credentials"},
        )
        await session.flush()
        error = problem(ProblemCode.UNAUTHENTICATED, 401, "Invalid email or password")
        return LoginOutcome(user=None, session=None, error=error, notice=notice)

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    if check.needs_rehash:
        user.password_hash = hash_password(password)
    issued = await _issue_session(session, user.id, meta, policy)
    await audit.record(
        session,
        action="auth.login",
        meta=meta,
        actor_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    return LoginOutcome(user=user, session=issued, error=None)


async def resolve_session(
    session: AsyncSession, raw_token: str, policy: SessionPolicy
) -> SessionPrincipal | None:
    now = now_utc()
    row = await session.execute(
        select(UserSession, User.is_platform_admin)
        .join(User, User.id == UserSession.user_id)
        .where(
            UserSession.token_hash == hash_token(raw_token),
            UserSession.revoked_at.is_(None),
            UserSession.idle_expires_at > now,
            UserSession.absolute_expires_at > now,
            User.deleted_at.is_(None),
        )
    )
    found = row.first()
    if found is None:
        return None
    user_session, is_admin = found
    if now - user_session.last_seen_at >= SESSION_TOUCH_INTERVAL:
        user_session.last_seen_at = now
        user_session.idle_expires_at = min(
            now + policy.idle_timeout, user_session.absolute_expires_at
        )
        await session.flush()
    return SessionPrincipal(
        user_id=user_session.user_id, session_id=user_session.id, is_platform_admin=is_admin
    )


async def logout(session: AsyncSession, principal: SessionPrincipal, meta: RequestMeta) -> None:
    await session.execute(
        update(UserSession)
        .where(UserSession.id == principal.session_id)
        .values(revoked_at=now_utc())
    )
    await audit.record(
        session,
        action="auth.logout",
        meta=meta,
        actor_id=principal.user_id,
        target_type="session",
        target_id=principal.session_id,
    )


async def get_user(session: AsyncSession, user_id: UUID) -> User:
    user = await session.get(User, user_id)
    if user is None or user.deleted_at is not None:
        raise problem(ProblemCode.UNAUTHENTICATED, 401)
    return user


async def update_me(
    session: AsyncSession,
    *,
    principal: SessionPrincipal,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> User:
    user = await get_user(session, principal.user_id)
    if "display_name" in changes:
        user.display_name = changes["display_name"].strip()
    if "settings" in changes:
        user.settings = {**user.settings, **changes["settings"]}
    await session.flush()
    await audit.record(
        session,
        action="user.update",
        meta=meta,
        actor_id=user.id,
        target_type="user",
        target_id=user.id,
        details={"fields": sorted(changes)},
    )
    await session.refresh(user)
    return user


async def list_sessions(session: AsyncSession, user_id: UUID) -> list[UserSession]:
    now = now_utc()
    rows = await session.scalars(
        select(UserSession)
        .where(
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.idle_expires_at > now,
            UserSession.absolute_expires_at > now,
        )
        .order_by(UserSession.last_seen_at.desc())
    )
    return list(rows)


async def revoke_session(
    session: AsyncSession, *, principal: SessionPrincipal, session_id: UUID, meta: RequestMeta
) -> None:
    result = await session.execute(
        update(UserSession)
        .where(
            UserSession.id == session_id,
            UserSession.user_id == principal.user_id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=now_utc())
    )
    if not result.rowcount:  # type: ignore[attr-defined]
        raise not_found()
    await audit.record(
        session,
        action="auth.session_revoke",
        meta=meta,
        actor_id=principal.user_id,
        target_type="session",
        target_id=session_id,
    )


async def change_password(
    session: AsyncSession,
    *,
    principal: SessionPrincipal,
    current_password: str,
    new_password: str,
    meta: RequestMeta,
    policy: SessionPolicy,
) -> IssuedSession:
    """Verify, set the new password, revoke every session and issue a fresh one (SC-03)."""
    user = await get_user(session, principal.user_id)
    if not verify_password(user.password_hash, current_password).ok:
        raise field_error("current_password", "Current password is incorrect", "invalid_password")
    normalized = _password_or_422(new_password, "new_password")
    user.password_hash = hash_password(normalized)
    await _revoke_sessions(session, user.id)
    issued = await _issue_session(session, user.id, meta, policy)
    await audit.record(
        session,
        action="auth.password_change",
        meta=meta,
        actor_id=user.id,
        target_type="user",
        target_id=user.id,
    )
    return issued


async def _require_platform_admin(session: AsyncSession, user_id: UUID) -> None:
    """403 unless the user is a platform admin now (re-read, not trusted from the session)."""
    user = await session.get(User, user_id)
    if user is None or user.deleted_at is not None or not user.is_platform_admin:
        raise forbidden()


async def deleted_organizations(session: AsyncSession, *, user_id: UUID) -> list[Organization]:
    """Platform admins: the deleted organizations still inside their restore window."""
    await _require_platform_admin(session, user_id)
    rows = await session.scalars(
        select(Organization)
        .where(
            Organization.deleted_at.is_not(None),
            Organization.deleted_at > now_utc() - ORG_RESTORE_WINDOW,
        )
        .order_by(Organization.deleted_at.desc(), Organization.id)
    )
    return list(rows)


async def restore_organization(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, meta: RequestMeta
) -> Organization:
    """Platform admins: undo an organization's deletion inside its window (05 §11 step 4).

    Its members, projects and settings come back as they were; runs cancelled by the deletion
    stay cancelled. Past the window it is ``404``, as the purge may have begun. If another
    organization took the slug meanwhile, this one gets a new one.
    """
    await _require_platform_admin(session, user_id)
    org = await session.scalar(
        select(Organization).where(Organization.id == org_id).with_for_update()
    )
    if org is None or org.deleted_at is None:
        raise not_found() if org is None else conflict("Organization is not deleted")
    if now_utc() - org.deleted_at > ORG_RESTORE_WINDOW:
        raise not_found()
    deleted_at = org.deleted_at
    taken = await session.scalar(
        select(func.count())
        .select_from(Organization)
        .where(Organization.slug == org.slug, Organization.deleted_at.is_(None))
    )
    if taken:
        org.slug = await _unique_org_slug(session, org.name)
    org.deleted_at = None
    await session.flush()
    await set_org(session, org.id)
    await audit.record(
        session,
        action="admin.org_restore",
        meta=meta,
        actor_id=user_id,
        organization_id=org.id,
        target_type="organization",
        target_id=org.id,
        details={"deleted_at": deleted_at.isoformat(), "slug_changed": bool(taken)},
    )
    await session.refresh(org)
    return org
