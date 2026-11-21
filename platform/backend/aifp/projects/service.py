"""Project service (13 §2.5-2.6, 05 §4.2, 09 SC-06..08).

Access rules: a project is visible to a user whose effective role (13 §1.3) is not None. Invisible
or unknown projects are 404; visible projects with an insufficient role are 403.
Runs inside the caller's tenant transaction; this module sets ``app.org_id`` itself once the owning
organization is known.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import ColumnElement, and_, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.db import project_org, set_org
from aifp.core.errors import conflict, forbidden, not_found
from aifp.core.ids import uuid7
from aifp.core.pagination import decode_cursor, encode_cursor, invalid_cursor
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.grants import scope_for
from aifp.iam.models import OrganizationMember, User
from aifp.iam.policy import (
    OrgPermission,
    OrgRole,
    ProjectPermission,
    ProjectRole,
    Visibility,
    cap_org_role,
    cap_project_role,
    effective_project_role,
    org_can,
    project_can,
)
from aifp.iam.service import membership_role, now_utc, org_role, require_org, slugify
from aifp.projects.models import Project, ProjectMember

RESTORE_WINDOW = timedelta(days=7)  # 13 §2.5
_MAX_SLUG_ATTEMPTS = 50

SortKey = Literal["-last_activity_at", "name", "-created_at"]
SORTS: dict[str, tuple[str, bool]] = {
    # sort key -> (column, descending)
    "-last_activity_at": ("last_activity_at", True),
    "name": ("name", False),
    "-created_at": ("created_at", True),
}


@dataclass(frozen=True, slots=True)
class ProjectAccess:
    project: Project
    org_role: OrgRole
    role: ProjectRole


@dataclass(frozen=True, slots=True)
class ProjectPage:
    items: list[tuple[Project, ProjectRole]]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class MemberView:
    user: User
    role: ProjectRole
    implicit: bool


async def _explicit_role(
    session: AsyncSession, project_id: UUID, user_id: UUID
) -> ProjectRole | None:
    role = await session.scalar(
        select(ProjectMember.role).where(
            ProjectMember.project_id == project_id, ProjectMember.user_id == user_id
        )
    )
    return ProjectRole(role) if role else None


async def load_access(
    session: AsyncSession, *, user_id: UUID, project_id: UUID, include_deleted: bool = False
) -> ProjectAccess:
    org_id = await project_org(session, project_id)
    if org_id is None:
        raise not_found()
    membership = await membership_role(session, user_id, org_id)
    if membership is None:
        raise not_found()
    await set_org(session, org_id)
    project = await session.get(Project, project_id)
    if project is None or (project.deleted_at is not None and not include_deleted):
        raise not_found()
    scope = scope_for(session, user_id)
    role = effective_project_role(
        membership,
        await _explicit_role(session, project_id, user_id),
        Visibility(project.visibility),
        scope,
    )
    capped_org_role = cap_org_role(membership, scope)
    if role is None or capped_org_role is None:
        raise not_found()
    return ProjectAccess(project=project, org_role=capped_org_role, role=role)


def require(access: ProjectAccess, permission: ProjectPermission) -> None:
    if not project_can(access.role, permission):
        raise forbidden()


async def _unique_project_slug(session: AsyncSession, org_id: UUID, name: str) -> str:
    base = slugify(name, "project")
    for attempt in range(_MAX_SLUG_ATTEMPTS):
        candidate = base if attempt == 0 else f"{base}-{attempt + 1}"
        taken = await session.scalar(
            select(func.count())
            .select_from(Project)
            .where(
                Project.organization_id == org_id,
                Project.slug == candidate,
                Project.deleted_at.is_(None),
            )
        )
        if not taken:
            return candidate
    return f"{base}-{uuid7().hex[-8:]}"


async def create_project(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    data: dict[str, Any],
    meta: RequestMeta,
) -> ProjectAccess:
    _, role_in_org = await require_org(session, user_id, org_id, OrgPermission.CREATE_PROJECT)
    project = Project(
        id=uuid7(),
        organization_id=org_id,
        slug=await _unique_project_slug(session, org_id, data["name"]),
        created_by=user_id,
        **data,
    )
    session.add(project)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise conflict("A project with this name was created concurrently; retry") from exc
    session.add(
        ProjectMember(
            organization_id=org_id,
            project_id=project.id,
            user_id=user_id,
            role=ProjectRole.MAINTAINER,
            added_by=user_id,
        )
    )
    await session.flush()
    await audit.record(
        session,
        action="project.create",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={"name": project.name, "mode": project.mode},
    )
    await session.refresh(project)
    # The creator is a maintainer; an API token still acts at its capped role (13 §1.3).
    acting = cap_project_role(ProjectRole.MAINTAINER, scope_for(session, user_id))
    assert acting is not None
    return ProjectAccess(project=project, org_role=role_in_org, role=acting)


async def list_projects(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    statuses: list[str],
    modes: list[str],
    q: str | None,
    sort: str,
    limit: int,
    cursor: str | None,
) -> ProjectPage:
    _, role_in_org = await require_org(session, user_id, org_id, OrgPermission.VIEW)
    scope = scope_for(session, user_id)
    if scope is not None:
        # Project roles derive from the uncapped membership and are capped per project (13 §1.3).
        role_in_org = await membership_role(session, user_id, org_id) or role_in_org
    sees_all = role_in_org in {OrgRole.OWNER, OrgRole.ADMIN}
    explicit = (
        select(ProjectMember.project_id, ProjectMember.role)
        .where(ProjectMember.user_id == user_id)
        .subquery()
    )
    query = (
        select(Project, explicit.c.role)
        .outerjoin(explicit, explicit.c.project_id == Project.id)
        .where(Project.organization_id == org_id, Project.deleted_at.is_(None))
    )
    if not sees_all:
        query = query.where(
            or_(explicit.c.role.is_not(None), Project.visibility == Visibility.ORGANIZATION)
        )
    if statuses:
        query = query.where(Project.status.in_(statuses))
    if modes:
        query = query.where(Project.mode.in_(modes))
    if q:
        query = query.where(Project.name.ilike(f"%{_escape_like(q)}%", escape="\\"))

    column_name, descending = SORTS[sort]
    column = getattr(Project, column_name)
    if cursor:
        query = query.where(_after(column_name, descending, decode_cursor(cursor)))
    order = (column.desc(), Project.id.desc()) if descending else (column.asc(), Project.id.asc())
    rows = list(await session.execute(query.order_by(*order).limit(limit + 1)))

    items: list[tuple[Project, ProjectRole]] = []
    for project, explicit_role in rows[:limit]:
        role = effective_project_role(
            role_in_org,
            ProjectRole(explicit_role) if explicit_role else None,
            Visibility(project.visibility),
            scope,
        )
        if role is not None:
            items.append((project, role))
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1][0]
        value = getattr(last, column_name)
        next_cursor = encode_cursor(
            {"v": value.isoformat() if isinstance(value, datetime) else value, "id": str(last.id)}
        )
    return ProjectPage(items=items, next_cursor=next_cursor)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_DATETIME_SORT_COLUMNS = frozenset({"last_activity_at", "created_at"})


def _after(column_name: str, descending: bool, position: dict[str, Any]) -> ColumnElement[bool]:
    column = getattr(Project, column_name)
    try:
        raw_value = position["v"]
        value: Any = (
            datetime.fromisoformat(raw_value)
            if column_name in _DATETIME_SORT_COLUMNS
            else str(raw_value)
        )
        last_id = UUID(str(position["id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise invalid_cursor() from exc
    if descending:
        return or_(column < value, and_(column == value, Project.id < last_id))
    return or_(column > value, and_(column == value, Project.id > last_id))


async def update_project(
    session: AsyncSession,
    *,
    access: ProjectAccess,
    user_id: UUID,
    changes: dict[str, Any],
    meta: RequestMeta,
) -> Project:
    require(access, ProjectPermission.UPDATE)
    project = access.project
    for key, value in changes.items():
        if key == "settings":
            project.settings = {**project.settings, **value}
        else:
            setattr(project, key, value)
    project.last_activity_at = now_utc()
    await session.flush()
    await audit.record(
        session,
        action="project.update",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={"fields": sorted(changes)},
    )
    await session.refresh(project)
    return project


async def delete_project(
    session: AsyncSession, *, access: ProjectAccess, user_id: UUID, meta: RequestMeta
) -> Project:
    require(access, ProjectPermission.DELETE)
    project = access.project
    project.deleted_at = now_utc()
    await session.flush()
    await audit.record(
        session,
        action="project.delete",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
    )
    return project


async def restore_project(
    session: AsyncSession, *, user_id: UUID, project_id: UUID, meta: RequestMeta
) -> ProjectAccess:
    access = await load_access(
        session, user_id=user_id, project_id=project_id, include_deleted=True
    )
    if not org_can(access.org_role, OrgPermission.RESTORE_PROJECT):
        raise forbidden()
    project = access.project
    if project.deleted_at is None:
        raise conflict("Project is not deleted")
    if now_utc() - project.deleted_at > RESTORE_WINDOW:
        raise not_found()
    taken = await session.scalar(
        select(func.count())
        .select_from(Project)
        .where(
            Project.organization_id == project.organization_id,
            Project.slug == project.slug,
            Project.deleted_at.is_(None),
        )
    )
    if taken:
        project.slug = await _unique_project_slug(session, project.organization_id, project.name)
    project.deleted_at = None
    await session.flush()
    # 05 §11: a project whose deletion cancelled its run comes back paused. The orchestrator
    # does this when the cancel completes; this covers a cancel recorded before it did.
    paused = await session.scalar(
        text(
            "UPDATE projects p SET paused_from_status = COALESCE(r.phase, 'planning'), "
            "status = 'paused' FROM (SELECT phase, status, cancel_reason FROM execution_runs "
            "WHERE project_id = :p AND kind <> 'test' ORDER BY run_no DESC LIMIT 1) r "
            "WHERE p.id = :p AND p.status <> 'paused' AND r.status = 'cancelled' "
            "AND r.cancel_reason = 'project_deleted' RETURNING p.id"
        ),
        {"p": project.id},
    )
    await audit.record(
        session,
        action="project.restore",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="project",
        target_id=project.id,
        details={"paused": paused is not None},
    )
    await session.refresh(project)
    return access


async def document_counts(session: AsyncSession, project_ids: list[UUID]) -> dict[UUID, int]:
    if not project_ids:
        return {}
    rows = await session.execute(
        text(
            "SELECT project_id, count(*) FROM project_documents "
            "WHERE project_id = ANY(:ids) AND deleted_at IS NULL GROUP BY project_id"
        ),
        {"ids": project_ids},
    )
    return {project_id: int(count) for project_id, count in rows}


async def document_count(session: AsyncSession, project_id: UUID) -> int:
    count = await session.scalar(
        text(
            "SELECT count(*) FROM project_documents WHERE project_id = :id AND deleted_at IS NULL"
        ),
        {"id": project_id},
    )
    return int(count or 0)


# --- members ---------------------------------------------------------------------------------


async def list_members(session: AsyncSession, *, access: ProjectAccess) -> list[MemberView]:
    require(access, ProjectPermission.VIEW)
    project = access.project
    explicit_rows = await session.execute(
        select(User, ProjectMember.role)
        .join(ProjectMember, ProjectMember.user_id == User.id)
        .where(ProjectMember.project_id == project.id)
    )
    views = {
        user.id: MemberView(user=user, role=ProjectRole(role), implicit=False)
        for user, role in explicit_rows
    }
    admin_rows = await session.execute(
        select(User)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == project.organization_id,
            OrganizationMember.role.in_([OrgRole.OWNER, OrgRole.ADMIN]),
        )
    )
    for user in admin_rows.scalars():
        # Org owners/admins are maintainers on every project (13 §1.3).
        views[user.id] = MemberView(
            user=user, role=ProjectRole.MAINTAINER, implicit=user.id not in views
        )
    return sorted(views.values(), key=lambda v: (v.user.display_name.lower(), str(v.user.id)))


async def put_member(
    session: AsyncSession,
    *,
    access: ProjectAccess,
    user_id: UUID,
    member_id: UUID,
    role: ProjectRole,
    meta: RequestMeta,
) -> ProjectMember:
    require(access, ProjectPermission.MANAGE_MEMBERS)
    project = access.project
    if await org_role(session, member_id, project.organization_id) is None:
        raise not_found()  # the user must be an org member (13 §2.6)
    member = await session.get(ProjectMember, (project.id, member_id))
    action = "project.member.update" if member else "project.member.add"
    previous = member.role if member else None
    if member is None:
        member = ProjectMember(
            organization_id=project.organization_id,
            project_id=project.id,
            user_id=member_id,
            role=role,
            added_by=user_id,
        )
        session.add(member)
    else:
        member.role = role
    await session.flush()
    await audit.record(
        session,
        action=action,
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="user",
        target_id=member_id,
        details={"from": previous, "to": role},
    )
    return member


async def remove_member(
    session: AsyncSession,
    *,
    access: ProjectAccess,
    user_id: UUID,
    member_id: UUID,
    meta: RequestMeta,
) -> None:
    require(access, ProjectPermission.MANAGE_MEMBERS)
    project = access.project
    member = await session.get(ProjectMember, (project.id, member_id))
    if member is None:
        raise not_found()
    await session.delete(member)
    await session.flush()
    await audit.record(
        session,
        action="project.member.remove",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="user",
        target_id=member_id,
        details={"role": member.role},
    )
