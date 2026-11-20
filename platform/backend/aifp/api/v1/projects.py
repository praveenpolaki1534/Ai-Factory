"""/api/v1/projects: lifecycle, listing and members (13 §2.5-2.6).

Not yet served (each arrives with its owner): budget creation on project creation (P2, 0006),
pause/resume/lifecycle (P3), ``active_run``/``current_version`` values (P3), Idempotency-Key replay.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.etag import etag_for, require_if_match
from aifp.api.v1.schemas import Name, Page, RequestModel, ResponseModel, Timestamp, UserRef
from aifp.core.db import tenant_transaction
from aifp.core.errors import field_error
from aifp.core.pagination import DEFAULT_LIMIT, MAX_LIMIT
from aifp.iam import service as iam_service
from aifp.iam.policy import ProjectRole
from aifp.iam.service import Principal
from aifp.llm import budget
from aifp.orchestrator import lifecycle
from aifp.projects import service
from aifp.projects.models import Project

router = APIRouter(prefix="/projects", tags=["projects"])

ProjectMode = Literal["build", "modernize", "migrate"]
ProjectStatus = Literal[
    "created",
    "analyzing",
    "planning",
    "architecture_ready",
    "developing",
    "integrating",
    "testing",
    "debugging",
    "reviewing",
    "completed",
    "failed",
    "paused",
]
AppType = Literal[
    "web_app", "api_service", "fullstack", "admin_dashboard", "static_site", "cli_tool", "other"
]
AiMode = Literal["economy", "balanced", "quality"]
Autonomy = Literal["autonomous", "supervised"]
VisibilityValue = Literal["private", "organization"]
# The roles that run tasks (orchestrator.plan.PLANNER_ROLES; the orchestrator runs none).
TaskRole = Literal[
    "requirements_analyst",
    "research",
    "architect",
    "database",
    "uiux",
    "frontend_dev",
    "backend_dev",
    "integrator",
    "migration",
    "testing",
    "debugging",
    "code_review",
    "devops",
    "documentation",
    "security",
]
TaskTokens = Annotated[int, Field(ge=10_000, le=100_000_000)]
RoleTokens = Annotated[int, Field(ge=10_000, le=1_000_000_000)]


class ProjectSettings(RequestModel):
    """Known ProjectSettings keys (05 §4.2); unknown keys are rejected.

    Token limits (07 §7.2): ``max_tokens_per_task`` is the token limit of each new task's budget
    (input plus output across its attempts, default 400,000); ``max_tokens_per_agent_role`` caps
    the tokens of each listed role's tasks in one run (no limit by default). The map is replaced
    as a whole; ``{}`` removes every role limit.
    """

    require_plan_approval: bool | None = None
    budget_enforced: bool | None = None
    max_llm_calls_per_run: Annotated[int, Field(ge=1, le=100_000)] | None = None
    max_tokens_per_task: TaskTokens | None = None
    max_tokens_per_agent_role: dict[TaskRole, RoleTokens] | None = None


class ProjectCreate(RequestModel):
    organization_id: UUID | None = None
    name: Name
    mode: ProjectMode
    app_type: AppType | None = None
    description: Annotated[str, Field(max_length=10_000)] | None = None
    tech_stack: dict[str, Any] = Field(default_factory=dict)
    source_stack: dict[str, Any] | None = None
    target_stack: dict[str, Any] | None = None
    ai_mode: AiMode = "balanced"
    autonomy: Autonomy = "supervised"
    visibility: VisibilityValue = "private"
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    # The project budget (13 §2.5); default: the org's default_project_budget_usd, else USD 25.
    budget_usd: Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=6)] | None = None


class ProjectPatch(RequestModel):
    name: Name | None = None
    description: Annotated[str, Field(max_length=10_000)] | None = None
    tech_stack: dict[str, Any] | None = None
    ai_mode: AiMode | None = None
    autonomy: Autonomy | None = None
    visibility: VisibilityValue | None = None
    settings: ProjectSettings | None = None


class ProjectStats(BaseModel):
    documents: int


class ProjectOut(ResponseModel):
    id: UUID
    organization_id: UUID
    name: str
    slug: str
    description: str | None
    mode: ProjectMode
    status: ProjectStatus
    app_type: AppType | None
    tech_stack: dict[str, Any]
    source_stack: dict[str, Any] | None
    target_stack: dict[str, Any] | None
    ai_mode: AiMode
    autonomy: Autonomy
    visibility: VisibilityValue
    settings: dict[str, Any]
    current_version: dict[str, Any] | None = None  # checkpoints arrive in P3
    active_run: dict[str, Any] | None = None  # runs arrive in P3
    my_role: ProjectRole
    stats: ProjectStats
    last_activity_at: Timestamp
    created_at: Timestamp
    updated_at: Timestamp


class DeletedOut(BaseModel):
    id: UUID
    deleted_at: Timestamp
    restorable_until: Timestamp


class ProjectMemberOut(BaseModel):
    user: UserRef
    role: ProjectRole
    implicit: bool


class ProjectRoleIn(RequestModel):
    role: ProjectRole


def _out(project: Project, role: ProjectRole, documents: int) -> ProjectOut:
    data = {
        column: getattr(project, column)
        for column in ProjectOut.model_fields
        if hasattr(project, column)
    }
    return ProjectOut.model_validate(
        {**data, "my_role": role, "stats": ProjectStats(documents=documents)}
    )


async def _default_org(db: AsyncSession, principal: Principal) -> UUID | None:
    """13 §1.4: the user's default organization; an API token's own organization (§1.2)."""
    if principal.grant is not None:
        return principal.grant.organization_id
    return (await iam_service.get_user(db, principal.user_id)).default_organization_id


@router.post("", status_code=status.HTTP_201_CREATED, response_model=ProjectOut)
async def create_project(
    body: ProjectCreate, response: Response, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> ProjectOut:
    data = body.model_dump(exclude={"organization_id", "budget_usd"})
    data["settings"] = body.settings.model_dump(exclude_none=True)
    async with tenant_transaction(db, user_id=principal.user_id):
        org_id = body.organization_id or await _default_org(db, principal)
        if org_id is None:
            raise field_error(
                "organization_id", "No organization selected and no default organization"
            )
        access = await service.create_project(
            db, user_id=principal.user_id, org_id=org_id, data=data, meta=meta
        )
        await budget.ensure_chain(
            db, org_id=org_id, project_id=access.project.id, project_limit_usd=body.budget_usd
        )
        response.headers["Location"] = f"/api/v1/projects/{access.project.id}"
        response.headers["ETag"] = etag_for(access.project.id, access.project.updated_at)
        return _out(access.project, access.role, documents=0)


@router.get("", response_model=Page[ProjectOut])
async def list_projects(
    db: DbDep,
    principal: PrincipalDep,
    org_id: UUID | None = None,
    status_filter: Annotated[list[ProjectStatus] | None, Query(alias="status")] = None,
    mode: Annotated[list[ProjectMode] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    sort: Literal["-last_activity_at", "name", "-created_at"] = "-last_activity_at",
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
) -> Page[ProjectOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        selected = org_id or await _default_org(db, principal)
        if selected is None:
            return Page(items=[])
        page = await service.list_projects(
            db,
            user_id=principal.user_id,
            org_id=selected,
            statuses=list(status_filter or []),
            modes=list(mode or []),
            q=q or None,
            sort=sort,
            limit=limit,
            cursor=cursor,
        )
        counts = await service.document_counts(db, [p.id for p, _ in page.items])
        items = [_out(p, role, counts.get(p.id, 0)) for p, role in page.items]
    return Page(items=items, next_cursor=page.next_cursor)


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(
    project_id: UUID, response: Response, db: DbDep, principal: PrincipalDep
) -> ProjectOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await service.load_access(db, user_id=principal.user_id, project_id=project_id)
        documents = await service.document_count(db, project_id)
        response.headers["ETag"] = etag_for(access.project.id, access.project.updated_at)
        return _out(access.project, access.role, documents)


@router.patch("/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: UUID,
    body: ProjectPatch,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    if_match: Annotated[str | None, Header()] = None,
) -> ProjectOut:
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if body.settings is not None:
        changes["settings"] = body.settings.model_dump(exclude_none=True)
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await service.load_access(db, user_id=principal.user_id, project_id=project_id)
        require_if_match(if_match, etag_for(access.project.id, access.project.updated_at))
        project = await service.update_project(
            db, access=access, user_id=principal.user_id, changes=changes, meta=meta
        )
        documents = await service.document_count(db, project_id)
        response.headers["ETag"] = etag_for(project.id, project.updated_at)
        return _out(project, access.role, documents)


@router.delete("/{project_id}", status_code=status.HTTP_202_ACCEPTED, response_model=DeletedOut)
async def delete_project(
    project_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> DeletedOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await service.load_access(db, user_id=principal.user_id, project_id=project_id)
        project = await service.delete_project(
            db, access=access, user_id=principal.user_id, meta=meta
        )
        # 05 §11 step 1: its run is cancelled and its preview stopped in the same transaction.
        await lifecycle.on_project_deleted(db, access)
    deleted_at = project.deleted_at
    assert deleted_at is not None
    return DeletedOut(
        id=project_id, deleted_at=deleted_at, restorable_until=deleted_at + service.RESTORE_WINDOW
    )


@router.post("/{project_id}/restore", response_model=ProjectOut)
async def restore_project(
    project_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> ProjectOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await service.restore_project(
            db, user_id=principal.user_id, project_id=project_id, meta=meta
        )
        documents = await service.document_count(db, project_id)
        return _out(access.project, access.role, documents)


@router.get("/{project_id}/members", response_model=Page[ProjectMemberOut])
async def list_project_members(
    project_id: UUID, db: DbDep, principal: PrincipalDep
) -> Page[ProjectMemberOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await service.load_access(db, user_id=principal.user_id, project_id=project_id)
        views = await service.list_members(db, access=access)
        items = [
            ProjectMemberOut(user=UserRef.model_validate(v.user), role=v.role, implicit=v.implicit)
            for v in views
        ]
    return Page(items=items)


@router.put("/{project_id}/members/{user_id}", response_model=ProjectMemberOut)
async def put_project_member(
    project_id: UUID,
    user_id: UUID,
    body: ProjectRoleIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> ProjectMemberOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await service.load_access(db, user_id=principal.user_id, project_id=project_id)
        member = await service.put_member(
            db,
            access=access,
            user_id=principal.user_id,
            member_id=user_id,
            role=body.role,
            meta=meta,
        )
        user = await iam_service.get_user(db, user_id)
        return ProjectMemberOut(
            user=UserRef.model_validate(user), role=ProjectRole(member.role), implicit=False
        )


@router.delete("/{project_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project_member(
    project_id: UUID, user_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await service.load_access(db, user_id=principal.user_id, project_id=project_id)
        await service.remove_member(
            db, access=access, user_id=principal.user_id, member_id=user_id, meta=meta
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
