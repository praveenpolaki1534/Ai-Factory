"""/api/v1/projects/{project_id}/requirements (13 §2.14): the unified specification as rows.

Served: list (filters and paging by key), detail (children, links), manual create and user
edits, plus ``/spec`` (the specification as Markdown with conflicts, ambiguities and sources)
and ``/traceability`` (the matrix, also as CSV). ``impl_status`` is read-only: the final
validation computes it (08 §B4). The architecture routes arrive with the architect's output.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response, status
from pydantic import Field
from sqlalchemy import text

from aifp.agents import analyst
from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.schemas import Page, RequestModel, ResponseModel, Timestamp
from aifp.core.db import tenant_transaction
from aifp.core.errors import field_error
from aifp.core.pagination import DEFAULT_LIMIT, MAX_LIMIT
from aifp.iam.policy import ProjectPermission
from aifp.integrations import service as integrations
from aifp.projects import service as projects
from aifp.requirements import architecture, questions, service, unify, views

router = APIRouter(prefix="/projects/{project_id}/requirements", tags=["requirements"])
views_router = APIRouter(prefix="/projects/{project_id}", tags=["requirements"])

Kind = Literal["functional", "non_functional", "constraint", "user_story", "acceptance_criterion"]
Priority = Literal["must", "should", "could", "wont"]
ReqStatus = Literal["draft", "confirmed", "conflicting", "duplicate", "rejected", "superseded"]
ImplStatus = Literal["implemented", "partial", "not_implemented", "blocked", "needs_human_input"]


class RequirementOut(ResponseModel):
    id: UUID
    req_key: str
    kind: Kind
    parent_id: UUID | None
    title: str
    description: str
    priority: Priority
    module_key: str | None
    req_status: ReqStatus
    impl_status: ImplStatus
    impl_evidence: dict[str, Any]
    source_refs: list[dict[str, Any]]
    conflict_group_id: UUID | None
    ambiguity_notes: str | None
    version: int
    created_by: Literal["agent", "user", "system"]
    created_at: Timestamp
    updated_at: Timestamp


class LinkOut(ResponseModel):
    id: UUID
    relation: str
    target_kind: str
    target_id: UUID | None
    target_ref: str | None
    confidence: float | None
    created_by: str
    created_at: Timestamp


class RequirementDetail(RequirementOut):
    children: list[RequirementOut]
    links: list[LinkOut]


class RequirementCreate(RequestModel):
    kind: Kind = "functional"
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=20_000)
    priority: Priority = "should"
    parent_id: UUID | None = None


class ConflictResolution(RequestModel):
    keep_id: UUID


class RequirementPatch(RequestModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=20_000)
    priority: Priority | None = None
    req_status: Literal["confirmed", "rejected"] | None = None
    conflict_resolution: ConflictResolution | None = None


@router.get("", response_model=Page[RequirementOut])
async def list_requirements(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    kind: Annotated[list[Kind] | None, Query()] = None,
    req_status: Annotated[list[ReqStatus] | None, Query()] = None,
    impl_status: Annotated[list[ImplStatus] | None, Query()] = None,
    priority: Annotated[list[Priority] | None, Query()] = None,
    module_key: Annotated[str | None, Query(max_length=100)] = None,
    q: Annotated[str | None, Query(max_length=120)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(pattern=r"^(REQ|US|AC)-[0-9.]{1,12}$")] = None,
) -> Page[RequirementOut]:
    """Ordered by key. ``cursor`` is the last key of the previous page."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        items, last = await service.list_requirements(
            db,
            access,
            kinds=list(kind or []),
            req_statuses=list(req_status or []),
            impl_statuses=list(impl_status or []),
            priorities=list(priority or []),
            module_key=module_key,
            q=q or None,
            after=cursor,
            limit=limit,
        )
        return Page(items=[RequirementOut.model_validate(r) for r in items], next_cursor=last)


@router.post("", response_model=RequirementOut, status_code=status.HTTP_201_CREATED)
async def create_requirement(
    project_id: UUID, body: RequirementCreate, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> RequirementOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        created = await service.create_by_user(
            db,
            access,
            user_id=principal.user_id,
            kind=body.kind,
            title=body.title,
            description=body.description,
            priority=body.priority,
            parent_id=body.parent_id,
            meta=meta,
        )
        return RequirementOut.model_validate(created)


class ExtractIn(RequestModel):
    document_ids: list[UUID] | None = Field(default=None, max_length=200)
    force: bool = False


class ExtractOut(ResponseModel):
    queued: list[UUID]
    skipped: list[UUID]


@router.post("/extract", response_model=ExtractOut, status_code=status.HTTP_202_ACCEPTED)
async def extract_requirements(
    project_id: UUID, body: ExtractIn, db: DbDep, principal: PrincipalDep
) -> ExtractOut:
    """Queue the requirements analyst (a model call per document part) for the project's
    ingested documents, or the given ones. Documents already extracted are skipped unless
    ``force``. Needs ``project:start_run``: it spends the project's budget."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        projects.require(access, ProjectPermission.START_RUN)
        rows = await db.execute(
            text(
                "SELECT d.id, d.metadata -> 'requirements' ->> 'status' = 'extracted' AS done "
                "FROM project_documents d WHERE d.project_id = :p AND d.deleted_at IS NULL "
                "AND d.status = 'ingested' AND d.duplicate_of_id IS NULL "
                "AND (CAST(:ids AS uuid[]) IS NULL OR d.id = ANY(CAST(:ids AS uuid[]))) "
                "AND EXISTS (SELECT 1 FROM document_chunks c WHERE c.document_id = d.id "
                "  AND NOT c.quarantined AND c.kind IN ('text','heading','table','code')) "
                "ORDER BY d.created_at, d.id"
            ),
            {"p": access.project.id, "ids": body.document_ids},
        )
        queued: list[UUID] = []
        skipped: list[UUID] = []
        for document_id, done in rows:
            if done and not body.force:
                skipped.append(document_id)
                continue
            await analyst.request(
                db,
                organization_id=access.project.organization_id,
                document_id=document_id,
                force=body.force,
            )
            queued.append(document_id)
        return ExtractOut(queued=queued, skipped=skipped)


class UnifyOut(ResponseModel):
    compared: int
    duplicates: int
    superseded: int
    conflict_groups: int
    borderline: int


@router.post("/unify", response_model=UnifyOut)
async def unify_requirements(project_id: UUID, db: DbDep, principal: PrincipalDep) -> UnifyOut:
    """Merge duplicate requirements and group contradicting ones (no model call). A conflict
    with a single winner by document precedence is resolved; the others wait for a person.
    Needs ``project:manage_sources``."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        projects.require(access, ProjectPermission.MANAGE_SOURCES)
        result = await unify.unify(
            db, organization_id=access.project.organization_id, project_id=access.project.id
        )
        await questions.refresh(
            db, organization_id=access.project.organization_id, project_id=access.project.id
        )
        return UnifyOut(**result.summary())


@router.get("/{requirement_id}", response_model=RequirementDetail)
async def get_requirement(
    project_id: UUID, requirement_id: UUID, db: DbDep, principal: PrincipalDep
) -> RequirementDetail:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        detail = await service.get_detail(db, access, requirement_id)
        return RequirementDetail(
            **RequirementOut.model_validate(detail.requirement).model_dump(),
            children=[RequirementOut.model_validate(c) for c in detail.children],
            links=[LinkOut.model_validate(link) for link in detail.links],
        )


@router.patch("/{requirement_id}", response_model=RequirementOut)
async def update_requirement(
    project_id: UUID,
    requirement_id: UUID,
    body: RequirementPatch,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> RequirementOut:
    """``conflict_resolution.keep_id`` must be this requirement: it is confirmed and the others
    of its conflict group are rejected."""
    changes = body.model_dump(exclude_unset=True, exclude={"conflict_resolution"})
    if body.conflict_resolution is not None:
        if body.conflict_resolution.keep_id != requirement_id:
            raise field_error("conflict_resolution.keep_id", "must be the requirement being edited")
        changes["keep"] = True
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        updated = await service.update(
            db,
            access,
            requirement_id=requirement_id,
            user_id=principal.user_id,
            changes=changes,
            meta=meta,
        )
        if changes.get("req_status") == "rejected" or changes.get("keep"):
            # E13: an item of the project's tool whose requirement was rejected hears about it.
            await integrations.queue_rejection_notes(
                db, organization_id=access.project.organization_id, project_id=project_id
            )
        return RequirementOut.model_validate(updated)


class SpecOut(ResponseModel):
    markdown: str
    version: int
    requirements_count: int
    conflicts: list[dict[str, Any]]
    ambiguities: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    assumptions: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Questions nobody answered before a scope was approved, and what the build "
        "assumes for each",
    )


class TraceabilityOut(ResponseModel):
    rows: list[dict[str, Any]]
    totals: dict[str, int]


@views_router.get("/spec", response_model=SpecOut)
async def get_spec(project_id: UUID, db: DbDep, principal: PrincipalDep) -> SpecOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        return SpecOut(**await views.spec(db, access))


@views_router.get(
    "/traceability",
    response_model=TraceabilityOut,
    responses={200: {"content": {"text/csv": {}}}},
)
async def get_traceability(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    format: Annotated[Literal["json", "csv"], Query()] = "json",
) -> Any:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        matrix = await views.traceability(db, access)
    if format == "csv":
        return Response(
            views.to_csv(matrix),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="traceability.csv"'},
        )
    return TraceabilityOut(**matrix)


class ArchitectureVersionOut(ResponseModel):
    id: UUID
    version: int
    status: Literal["draft", "approved", "superseded"]
    summary: str
    created_at: Timestamp
    approved_at: Timestamp | None


class ArchitectureOut(ArchitectureVersionOut):
    stack: dict[str, Any]
    components: list[dict[str, Any]]
    data_model: dict[str, Any]
    decisions: list[dict[str, Any]]
    markdown: str


class ArchitectureVersionsOut(ResponseModel):
    items: list[ArchitectureVersionOut]


class ModuleOut(ResponseModel):
    id: UUID
    module_key: str
    name: str
    kind: str
    description: str | None
    paths: list[str]
    depends_on: list[str]
    owner_role: str | None
    status: Literal["planned", "in_progress", "implemented", "verified"]
    requirements: list[str]


class ModulesOut(ResponseModel):
    items: list[ModuleOut]


@views_router.get("/architecture", response_model=ArchitectureOut)
async def get_architecture(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ArchitectureOut:
    """The approved architecture (else the latest version) with its Markdown; ``404`` until the
    architect has produced one."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        found = await architecture.current(db, access)
        return ArchitectureOut(
            id=found.id,
            version=found.version,
            status=found.status,  # type: ignore[arg-type]
            summary=found.summary,
            created_at=found.created_at,
            approved_at=found.approved_at,
            stack=found.stack,
            components=found.components,
            data_model=found.data_model,
            decisions=found.decisions,
            markdown=architecture.markdown(found),
        )


@views_router.get("/architecture/versions", response_model=ArchitectureVersionsOut)
async def list_architecture_versions(
    project_id: UUID, db: DbDep, principal: PrincipalDep
) -> ArchitectureVersionsOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        found = await architecture.versions(db, access)
        return ArchitectureVersionsOut(
            items=[ArchitectureVersionOut.model_validate(v) for v in found]
        )


@views_router.get("/modules", response_model=ModulesOut)
async def list_modules(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ModulesOut:
    """The modules of the current architecture, each with its requirement keys."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
        found = await architecture.modules(db, access)
        return ModulesOut(items=[ModuleOut.model_validate(m) for m in found])
