"""The transformation dossier of an imported application (18 §6.2).

- ``GET /transformation/sections``: the sections a dossier can have, by depth, which of them
  this platform writes today, and whether web research is on (a search provider is configured).
- ``POST /projects/{id}/transform`` (``project:start_run``): start a ``transform`` run. It
  studies the project's current code and writes the project's next dossier version; it writes
  no code. The body gives the depth and the business context (all optional).
- ``GET /projects/{id}/dossiers``: every version, newest first, with its items counted.
- ``GET /projects/{id}/dossiers/{version}``: a version with its sections and current items.
- ``GET …/dossiers/{version}/document``: the dossier as Markdown.
- ``GET …/dossiers/{version}/prototype``: the prototype's screens as they are and as
  proposed, with the changes behind them; ``…/prototype/page`` draws one of the two as a
  self-contained HTML document in a theme and a UI style (no script, sandboxed).
- ``GET …/dossiers/{version}/prd``: the product requirements document, assembled from the
  version's items as they are now; ``…/prd/summary`` gives its figures and phases.
- ``GET …/dossiers/{version}/items/{key}/history``: every revision of an item.
- ``PATCH …/dossiers/{version}/items/{key}`` (``project:approve_plan``): decide on an item
  (approve, reject, defer, or back to proposed), edit its text or class, or answer a question.
  An edit is a new revision; the answer names the sections the change made stale.
- ``POST …/dossiers/{version}/regenerate`` (``project:start_run``): a new version from this
  one, writing again the stale sections (or the ones named) and everything written from them.
- ``GET …/dossiers/{a}/diff/{b}``: what changed between two versions.
- ``GET …/dossiers/{version}/approval``: whether the version can be submitted and why not, and
  what its approval would cover. ``POST …/submit`` (``project:start_run``) asks for the
  approval, decided in the inbox by a maintainer; ``POST …/withdraw`` takes it back.
- ``GET …/dossiers/{version}/execution``: the migration and the feature runs that follow it,
  with what can start now. ``POST …/steps/{step}/start`` (``project:start_run``) starts a step:
  a feature run for its approved requirements, held to the migrated version.

Reading needs ``project:view``. A dossier that is approved or superseded is read-only, and so
is one that waits for its approval.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from aifp.agents import transform
from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.runs import IdempotencyKey, RunOut, run_out
from aifp.api.v1.schemas import RequestModel
from aifp.brand import custom as custom_colors
from aifp.brand import service as brand_service
from aifp.brand import styles as brand_styles
from aifp.brand import themes as brand_themes
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, field_error, not_found
from aifp.core.objectstore import ObjectStore
from aifp.iam import audit
from aifp.iam.policy import ProjectPermission
from aifp.orchestrator import approvals, budgets, service
from aifp.projects.service import load_access, require
from aifp.transform import approval as dossier_approval
from aifp.transform import facts as fact_pack
from aifp.transform import model, prd, prototype, render, research, store, strategies

router = APIRouter(tags=["transformation"])

Depth = Literal["quick", "standard", "deep"]
Decision = Literal["proposed", "approved", "rejected", "deferred"]
ItemClass = Literal["existing", "mandatory", "improvement", "future"]


class TransformationSectionOut(BaseModel):
    key: str
    title: str
    summary: str
    role: str
    reads: list[str]
    depths: list[str]
    available: bool = Field(description="whether this platform writes the section today")


class ResearchStatusOut(BaseModel):
    enabled: bool = Field(description="whether a search provider is configured")
    provider: str | None
    cache_days: int = Field(description="how long a search's results are reused")


class TransformationSectionListOut(BaseModel):
    items: list[TransformationSectionOut]
    research: ResearchStatusOut


class BusinessContext(RequestModel):
    """What the client says about the business. Every field is optional; a missing one is named
    in the dossier wherever a recommendation depends on it."""

    objectives: str | None = Field(default=None, max_length=2000)
    users: str | None = Field(default=None, max_length=1000, description="who uses it, markets")
    budget: str | None = Field(default=None, max_length=300)
    timeline: str | None = Field(default=None, max_length=300)
    team: str | None = Field(default=None, max_length=500)
    compliance: list[str] = Field(default_factory=list, max_length=12)
    constraints: str | None = Field(default=None, max_length=2000, description="must not change")
    preferred_stack: str | None = Field(default=None, max_length=300)
    day_rate_usd: float | None = Field(
        default=None, gt=0, le=100_000,
        description="what a person-day costs the client; without it, effort is shown in days",
    )  # fmt: skip

    def stated(self) -> dict[str, Any]:
        """Only what the client filled in: an empty field is a missing one."""
        return {k: v for k, v in self.model_dump().items() if v not in (None, "", [])}


class TransformIn(RequestModel):
    depth: Depth = "standard"
    context: BusinessContext = Field(default_factory=BusinessContext)


class RegenerateIn(RequestModel):
    sections: list[str] | None = Field(
        default=None, max_length=12,
        description="sections to write again; the stale ones when left out",
    )  # fmt: skip
    context: BusinessContext | None = Field(
        default=None, description="a changed business context; the version's own when left out"
    )


class TransformRunOut(RunOut):
    pass


class DossierSectionOut(BaseModel):
    key: str
    title: str
    summary: str
    role: str
    status: str
    stale: bool
    items: int
    cost_usd: str | None
    model: str | None
    generated_at: datetime | None
    notes: list[str]
    carried_from: int | None


class DossierOut(BaseModel):
    id: UUID
    version: int
    parent_version: int | None
    status: str
    depth: str
    commit_sha: str
    run_id: UUID
    context: dict[str, Any]
    selected_strategy: str | None
    sections: list[DossierSectionOut]
    counts: dict[str, Any]
    editable: bool
    approval_id: UUID | None
    approval_status: str | None
    created_at: datetime
    approved_at: datetime | None


class DossierListOut(BaseModel):
    items: list[DossierOut]


class DossierEvidenceOut(BaseModel):
    kind: str = Field(description="code, runtime, web, client or assumption")
    ref: str
    url: str | None = None
    title: str | None = None
    quote: str | None = None
    retrieved_at: str | None = None
    note: str | None = None
    via: str | None = None


class DossierItemOut(BaseModel):
    key: str
    revision: int
    section: str
    kind: str
    item_class: str
    title: str
    body_md: str
    data: dict[str, Any]
    evidence: list[DossierEvidenceOut]
    basis: str = Field(description="the strongest evidence class the item has")
    confidence: float | None
    origin: str
    status: str
    stale: bool
    depends_on: list[str]
    note: str | None
    decided_at: datetime | None
    updated_at: datetime


class DossierDetailOut(DossierOut):
    items: list[DossierItemOut]


class DossierItemPatchIn(RequestModel):
    status: Decision | None = None
    note: str | None = Field(default=None, max_length=2000)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    body_md: str | None = Field(default=None, max_length=20_000)
    item_class: ItemClass | None = None
    answer: str | None = Field(default=None, max_length=4000, description="a question's answer")
    accepts_difference: list[str] | None = Field(
        default=None,
        max_length=20,
        description="Endpoints (an id, or METHOD /path) that may answer differently after the "
        "migration because of this item; approved with it as known differences",
    )


class DossierItemPatchOut(BaseModel):
    item: DossierItemOut
    stale_sections: list[str] = Field(description="sections this change made stale")


class DossierItemHistoryOut(BaseModel):
    items: list[DossierItemOut]


class PrdPhaseOut(BaseModel):
    phase: int
    name: str
    requirements: list[str]
    must: int


class PrdSummaryOut(BaseModel):
    requirements: int
    by_class: dict[str, int] = Field(description="existing, mandatory, improvement, future")
    by_priority: dict[str, int]
    undecided: int
    verified: int = Field(description="requirements that rest on the code or the running app")
    strategy: str | None
    strategy_basis: str
    phases: list[PrdPhaseOut]


class PrototypeScreenOut(BaseModel):
    id: str
    title: str
    pattern: str
    module: str | None
    variant: str = Field(description="existing, changed or new")
    changes: list[str] = Field(description="keys of the screen changes that touched it")


class PrototypeChangeOut(BaseModel):
    key: str
    title: str
    status: str
    item_class: str
    screen: str | None
    source: str | None
    shown: bool = Field(description="whether the proposed prototype includes it")


class PrototypeLookOut(BaseModel):
    key: str
    name: str
    summary: str
    approximate: bool = False


class PrototypeOut(BaseModel):
    available: bool = Field(description="whether this version has a prototype section")
    summary: dict[str, Any]
    current: list[PrototypeScreenOut]
    proposed: list[PrototypeScreenOut]
    changes: list[PrototypeChangeOut]
    styles: list[PrototypeLookOut]
    layouts: list[str]
    style: str = Field(description="the project's UI style, the proposed prototype's default")
    theme: str


class DossierStepOut(BaseModel):
    step: int
    name: str
    requirements: list[str]
    must: int


class KnownDifferenceOut(BaseModel):
    item: str
    title: str
    endpoints: list[str]


class DossierApprovalOut(BaseModel):
    version: int
    status: str
    approval_id: UUID | None
    approval_status: str | None
    payload_sha256: str | None
    can_submit: bool
    blockers: list[str]
    strategy: str | None
    strategy_name: str | None
    steps: list[DossierStepOut]
    known_differences: list[KnownDifferenceOut]


class ExecutionRunRefOut(BaseModel):
    run_id: UUID
    run_no: int
    status: str


class ExecutionStepOut(DossierStepOut):
    run: ExecutionRunRefOut | None
    can_start: bool
    reason: str | None


class DossierExecutionOut(BaseModel):
    version: int
    approved: bool
    strategy: str | None
    migration: dict[str, Any]
    migration_run: ExecutionRunRefOut | None
    can_migrate: bool
    reason: str | None
    steps: list[ExecutionStepOut]


class DossierDiffEntryOut(BaseModel):
    key: str
    section: str
    title: str
    status: str
    fields: list[str] = Field(default_factory=list)
    before: dict[str, Any] = Field(default_factory=dict)


class DossierDiffOut(BaseModel):
    before_version: int
    after_version: int
    added: list[DossierDiffEntryOut]
    removed: list[DossierDiffEntryOut]
    changed: list[DossierDiffEntryOut]


def _evidence(entry: dict[str, Any]) -> DossierEvidenceOut:
    return DossierEvidenceOut(
        kind=str(entry.get("class") or "assumption"),
        ref=str(entry.get("ref") or ""),
        **{k: (str(entry[k]) if entry.get(k) is not None else None)
           for k in ("url", "title", "quote", "retrieved_at", "note", "via")},
    )  # fmt: skip


def _item(item: store.Item) -> DossierItemOut:
    return DossierItemOut(
        key=item.key,
        revision=item.revision,
        section=item.section,
        kind=item.kind,
        item_class=item.item_class,
        title=item.title,
        body_md=item.body_md,
        data=item.data,
        evidence=[_evidence(e) for e in item.evidence],
        basis=item.basis,
        confidence=item.confidence,
        origin=item.origin,
        status=item.status,
        stale=item.stale,
        depends_on=item.depends_on,
        note=item.note,
        decided_at=item.decided_at,
        updated_at=item.updated_at,
    )


def _when(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _dossier(dossier: store.Dossier, counts: dict[str, Any],
             per_section: dict[str, int] | None = None,
             approval_status: str | None = None) -> dict[str, Any]:  # fmt: skip
    sections = []
    for key in model.ORDER:
        state = dossier.sections.get(key)
        if state is None:
            continue
        meta = model.BY_KEY[key]
        sections.append(
            DossierSectionOut(
                key=key,
                title=meta.title,
                summary=meta.summary,
                role=meta.role,
                status=str(state.get("status") or "pending"),
                stale=bool(state.get("stale")),
                items=(per_section or {}).get(key, 0),
                cost_usd=state.get("cost_usd"),
                model=state.get("model"),
                generated_at=_when(state.get("generated_at")),
                notes=[str(n) for n in state.get("notes") or []],
                carried_from=state.get("carried_from"),
            )
        )
    return {
        "id": dossier.id,
        "version": dossier.version,
        "parent_version": dossier.parent_version,
        "status": dossier.status,
        "depth": dossier.depth,
        "commit_sha": dossier.commit_sha,
        "run_id": dossier.run_id,
        "context": dossier.context,
        "selected_strategy": dossier.selected_strategy,
        "sections": sections,
        "counts": counts,
        "editable": dossier.open and approval_status != "pending",
        "approval_id": dossier.approval_id,
        "approval_status": approval_status,
        "created_at": dossier.created_at,
        "approved_at": dossier.approved_at,
    }


@router.get("/transformation/sections", response_model=TransformationSectionListOut)
async def sections(principal: PrincipalDep) -> TransformationSectionListOut:
    """The sections of a dossier, in the order they are written."""
    return TransformationSectionListOut(
        research=ResearchStatusOut(**research.status()),
        items=[
            TransformationSectionOut(
                key=s.key, title=s.title, summary=s.summary, role=s.role, reads=list(s.reads),
                depths=list(s.depths), available=s.key in transform.WRITERS,
            )
            for s in model.SECTIONS
        ]
    )  # fmt: skip


async def _start(
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    project_id: UUID,
    params: dict[str, Any],
    idempotency_key: str | None,
) -> RunOut:
    access = await load_access(db, user_id=principal.user_id, project_id=project_id)
    require(access, ProjectPermission.START_RUN)
    current = await db.scalar(
        text("SELECT current_version_id FROM projects WHERE id = :p"), {"p": project_id}
    )
    if current is None:
        raise conflict(
            "The project has no code to study yet: import a repository first",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    if not transform.sections_to_write(params["depth"], params.get("sections")):
        raise field_error("sections", "None of these sections can be written", "invalid_value")
    await budgets.require_room(
        db, organization_id=access.project.organization_id, project_id=project_id,
        approval_path=True,
    )  # fmt: skip
    run = await service.create_run(
        db,
        organization_id=access.project.organization_id,
        project_id=project_id,
        kind="transform",
        params={"transform": params},
        requested_by=principal.user_id,
        idempotency_key=idempotency_key,
    )
    await audit.record(
        db,
        action="transformation.start",
        meta=meta,
        actor_id=principal.user_id,
        organization_id=access.project.organization_id,
        project_id=project_id,
        target_type="execution_run",
        target_id=run.id,
        details={"run_no": run.run_no, "depth": params["depth"],
                 "base_version": params.get("base_version"),
                 "sections": params.get("sections")},
    )  # fmt: skip
    return await run_out(db, run)


@router.post(
    "/projects/{project_id}/transform",
    response_model=TransformRunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_transform(
    project_id: UUID,
    body: TransformIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    """Study the project's current code and write its next dossier version (18 §3)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        params = {
            "depth": body.depth,
            "context": body.context.stated(),
        }
        return await _start(db, principal, meta, project_id, params, idempotency_key)


async def _get(db: DbDep, project_id: UUID, version: int, *, lock: bool = False) -> store.Dossier:
    dossier = await store.get(db, project_id, version, lock=lock)
    if dossier is None:
        raise not_found()
    return dossier


async def _not_waiting(db: DbDep, dossier: store.Dossier) -> None:
    if await store.approval_status(db, dossier) == "pending":
        raise conflict(
            f"Version {dossier.version} waits for its approval: withdraw it to change it",
            ProblemCode.INVALID_STATE_TRANSITION,
        )


def _per_section(items: list[store.Item]) -> dict[str, int]:
    counted: dict[str, int] = {}
    for item in items:
        counted[item.section] = counted.get(item.section, 0) + 1
    return counted


@router.get("/projects/{project_id}/dossiers", response_model=DossierListOut)
async def list_dossiers(project_id: UUID, db: DbDep, principal: PrincipalDep) -> DossierListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        out = []
        for dossier, by_status in await store.listing(db, project_id):
            counts = {"total": sum(by_status.values()), "by_status": by_status}
            waiting = await store.approval_status(db, dossier)
            out.append(DossierOut(**_dossier(dossier, counts, approval_status=waiting)))
    return DossierListOut(items=out)


@router.get("/projects/{project_id}/dossiers/{version}", response_model=DossierDetailOut)
async def get_dossier(
    project_id: UUID, version: int, db: DbDep, principal: PrincipalDep
) -> DossierDetailOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        dossier = await _get(db, project_id, version)
        items = await store.items(db, dossier.id)
        waiting = await store.approval_status(db, dossier)
    return DossierDetailOut(
        **_dossier(dossier, store.counts(items), _per_section(items), waiting),
        items=[_item(i) for i in items],
    )


@router.get("/projects/{project_id}/dossiers/{version}/document")
async def dossier_document(
    project_id: UUID, version: int, db: DbDep, principal: PrincipalDep
) -> Response:
    """The dossier as one Markdown document: every item with its decision and its evidence."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        dossier = await _get(db, project_id, version)
        items = await store.items(db, dossier.id)
        name = access.project.name
    body = render.dossier_markdown(dossier, items, project=name)
    return Response(
        content=body,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="dossier-v{version}.md"'},
    )


async def _prototype(
    db: DbDep, request: Request, org_id: UUID, dossier: store.Dossier
) -> tuple[dict[str, Any], dict[str, Any], list[store.Item]]:
    """The dossier's prototype: the application as it is (from the commit's facts), as proposed
    (the screen changes that stand, applied), and every screen change of the version."""
    objects: ObjectStore | None = getattr(request.app.state, "object_store", None)
    facts = (
        await fact_pack.stored(objects, org_id, dossier.project_id, dossier.commit_sha)
        if objects is not None
        else None
    )
    if facts is None:
        raise conflict(
            "The facts read from this version's code are not available any more: start a new "
            "study to rebuild them",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    changes = [
        i for i in await store.items(db, dossier.id, section="prototype")
        if i.kind == "screen_change"
    ]  # fmt: skip
    base = prototype.current(facts)
    return base, prototype.proposed(base, changes), changes


def _screens(spec: dict[str, Any]) -> list[PrototypeScreenOut]:
    return [
        PrototypeScreenOut(
            id=s["id"], title=s["title"], pattern=s["pattern"], module=s.get("module"),
            variant=str(s.get("variant") or "existing"),
            changes=[c["item"] for c in s.get("changes") or []],
        )
        for s in spec["screens"]
    ]  # fmt: skip


@router.get("/projects/{project_id}/dossiers/{version}/prototype", response_model=PrototypeOut)
async def dossier_prototype(
    project_id: UUID, version: int, request: Request, db: DbDep, principal: PrincipalDep
) -> PrototypeOut:
    """What the prototype shows: each screen as it is and as proposed, and the screen changes
    with whether a person's decision keeps them in the proposed one."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        dossier = await _get(db, project_id, version)
        base, shown, changes = await _prototype(
            db, request, access.project.organization_id, dossier
        )
        brand = await brand_service.get(db, project_id)
    standing = {c.key for c in prototype.counted(changes)}
    return PrototypeOut(
        available="prototype" in dossier.sections,
        summary=prototype.summary(base, shown),
        current=_screens(base),
        proposed=_screens(shown),
        changes=[
            PrototypeChangeOut(
                key=c.key, title=c.title, status=c.status, item_class=c.item_class,
                screen=c.data.get("screen"), source=c.data.get("source"),
                shown=c.key in standing,
            )
            for c in changes
        ],
        styles=[
            PrototypeLookOut(key=s.key, name=s.name, summary=s.summary, approximate=s.approximate)
            for s in brand_styles.STYLES
        ],
        layouts=list(prototype.LAYOUTS),
        style=brand.style_key or brand_styles.DEFAULT_STYLE,
        theme=brand.theme_key or brand_themes.DEFAULT_THEME,
    )  # fmt: skip


# A prototype page runs nothing and loads nothing: styles only, and it is its own origin.
PROTOTYPE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"


@router.get("/projects/{project_id}/dossiers/{version}/prototype/page")
async def dossier_prototype_page(
    project_id: UUID,
    version: int,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    variant: Literal["current", "proposed"] = "proposed",
    style: str | None = Query(default=None, max_length=40),
    theme: str | None = Query(default=None, max_length=40),
    mode: Literal["light", "dark"] = "light",
    layout: Literal["sidebar", "topnav"] = "sidebar",
) -> Response:
    """The prototype as one HTML document. ``current`` is the application's structure as read
    from its code, in the plain default look; ``proposed`` applies the screen changes that
    stand, in the project's theme and UI style (or the ones asked for). It has no script and is
    served sandboxed: screens are reached by following links."""
    if style is not None and style not in brand_styles.BY_KEY:
        raise field_error("style", "That UI style is not in the catalog", "invalid_value")
    known_themes = {t.key for t in brand_themes.THEMES}
    if theme is not None and theme not in known_themes:
        raise field_error("theme", "That theme is not in the catalog", "invalid_value")
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        dossier = await _get(db, project_id, version)
        base, shown, _ = await _prototype(db, request, access.project.organization_id, dossier)
        brand = await brand_service.get(db, project_id)
        name = brand.app_name or access.project.name
    if variant == "current":
        body = prototype.page(
            base, title=name, layout="sidebar",
            banner="The application as it is: its structure read from the code, not its look.",
        )  # fmt: skip
    else:
        chosen = brand_themes.get(theme or brand.theme_key)
        if theme is None and brand.colors is not None:
            chosen = custom_colors.customize(chosen, brand.colors)
        body = prototype.page(
            shown, title=name, theme=chosen, style=style or brand.style_key, mode=mode,
            layout=layout, banner="Proposed: a prototype with made-up sample data.",
        )  # fmt: skip
    return Response(
        content=body,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Security-Policy": PROTOTYPE_CSP,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/projects/{project_id}/dossiers/{version}/prd")
async def dossier_prd(
    project_id: UUID, version: int, db: DbDep, principal: PrincipalDep
) -> Response:
    """The product requirements document of this version as Markdown, assembled from its items
    as they are now: a rejected item is not in it, a deferred one is optional future."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        dossier = await _get(db, project_id, version)
        items = await store.items(db, dossier.id)
        name = access.project.name
    return Response(
        content=prd.render(dossier, items, project=name),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="prd-v{version}.md"'},
    )


@router.get("/projects/{project_id}/dossiers/{version}/prd/summary", response_model=PrdSummaryOut)
async def dossier_prd_summary(
    project_id: UUID, version: int, db: DbDep, principal: PrincipalDep
) -> PrdSummaryOut:
    """The PRD's figures: requirements by class and priority, and the development phases."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        dossier = await _get(db, project_id, version)
        items = await store.items(db, dossier.id)
    return PrdSummaryOut(**prd.summary(dossier, items))


@router.get(
    "/projects/{project_id}/dossiers/{version}/items/{key}/history",
    response_model=DossierItemHistoryOut,
)
async def item_history(
    project_id: UUID, version: int, key: str, db: DbDep, principal: PrincipalDep
) -> DossierItemHistoryOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        dossier = await _get(db, project_id, version)
        revisions = await store.history(db, dossier.id, key)
    if not revisions:
        raise not_found()
    return DossierItemHistoryOut(items=[_item(i) for i in revisions])


@router.patch(
    "/projects/{project_id}/dossiers/{version}/items/{key}", response_model=DossierItemPatchOut
)
async def patch_item(
    project_id: UUID,
    version: int,
    key: str,
    body: DossierItemPatchIn,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> DossierItemPatchOut:
    """Decide on an item, edit it, or answer a question (18 §4.3). The edit comes first, so one
    request can reword an item and approve the new wording."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.APPROVE_PLAN)
        dossier = await _get(db, project_id, version, lock=True)
        if not dossier.open:
            raise conflict(
                f"Version {version} is {dossier.status}: start a new version to change it",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        await _not_waiting(db, dossier)
        current = await store.item(db, dossier.id, key)
        if current is None:
            raise not_found()
        accepted: list[str] | None = None
        if body.accepts_difference is not None:
            objects: ObjectStore | None = getattr(request.app.state, "object_store", None)
            facts = (
                await fact_pack.stored(
                    objects, access.project.organization_id, project_id, dossier.commit_sha
                )
                if objects is not None
                else None
            )
            accepted, unknown = dossier_approval.clean_endpoints(body.accepts_difference, facts)
            if unknown:
                raise field_error(
                    "accepts_difference",
                    f"The application has no endpoint {unknown[0]!r}: give its id or its "
                    "method and path, such as POST /posts/{post}/comments",
                    "invalid_value",
                )
        if body.answer is not None and current.kind != "question":
            raise field_error("answer", "Only a question takes an answer", "invalid_value")
        stale: list[str] = []
        edits = body.title is not None or body.body_md is not None or body.item_class is not None
        stated: dict[str, Any] = {}
        if body.answer is not None:
            stated["answer"] = body.answer
        if accepted is not None:
            stated["accepts_difference"] = accepted
        if edits or stated:
            edited = await store.edit(
                db, dossier, key, user_id=principal.user_id, title=body.title,
                body_md=body.body_md, item_class=body.item_class, data=stated or None,
                rewrites=edits or body.answer is not None,
            )  # fmt: skip
            if edited is not None:
                current, stale = edited
        if body.status is not None or body.note is not None:
            decided = await store.decide(
                db, dossier, key, status=body.status or current.status,
                note=body.note if body.note is not None else current.note,
                user_id=principal.user_id,
            )  # fmt: skip
            if decided is not None:
                current = decided[0]
                stale = list(dict.fromkeys([*stale, *decided[1]]))
            if current.kind == "strategy":
                # One strategy is chosen: approving it selects it for the dossier. What is
                # written for a strategy (the requirements, the prototype) no longer follows
                # when the choice changes.
                selected = await store.select_strategy(db, dossier, current)
                written_for = (dossier.sections.get("requirements") or {}).get("written_for")
                # Choosing the strategy the requirements were written for changes nothing.
                if selected != dossier.selected_strategy and selected not in {None, written_for}:
                    marked = await store.mark_stale(db, dossier, ["requirements", "prototype"])
                    stale = list(dict.fromkeys([*stale, *marked]))
        await audit.record(
            db,
            action="transformation.item_update",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=access.project.organization_id,
            project_id=project_id,
            target_type="dossier_item",
            target_id=current.id,
            details={"version": version, "key": key, "status": current.status,
                     "revision": current.revision, "edited": edits or bool(stated),
                     "stale_sections": stale},
        )  # fmt: skip
    return DossierItemPatchOut(item=_item(current), stale_sections=stale)


@router.post(
    "/projects/{project_id}/dossiers/{version}/regenerate",
    response_model=TransformRunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def regenerate(
    project_id: UUID,
    version: int,
    body: RegenerateIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    """A new version from this one: the stale sections (or the named ones) and everything
    written from them are written again; the rest is carried over with its decisions."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        dossier = await _get(db, project_id, version)
        await _not_waiting(db, dossier)
        wanted = body.sections
        if wanted is None:
            wanted = [k for k, state in dossier.sections.items() if state.get("stale")]
        unknown = [s for s in wanted if s not in dossier.sections]
        if unknown:
            raise field_error(
                "sections", f"Version {version} has no section {unknown[0]!r}", "invalid_value"
            )
        if not wanted and body.context is None:
            raise conflict(
                "Nothing in this version is stale: name the sections to write again",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        context = body.context.stated() if body.context is not None else dossier.context
        params = {
            "depth": dossier.depth,
            "context": context,
            "base_version": dossier.version,
            # A changed context changes what every section is written from.
            "sections": wanted or list(dossier.sections),
            # Sections named in the request are written again even from unchanged inputs.
            "force": list(body.sections or []),
        }
        return await _start(db, principal, meta, project_id, params, idempotency_key)


@router.get("/projects/{project_id}/dossiers/{before}/diff/{after}", response_model=DossierDiffOut)
async def diff_dossiers(
    project_id: UUID, before: int, after: int, db: DbDep, principal: PrincipalDep
) -> DossierDiffOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        old = await _get(db, project_id, before)
        new = await _get(db, project_id, after)
        changes = store.diff(await store.items(db, old.id), await store.items(db, new.id))
    return DossierDiffOut(
        before_version=before,
        after_version=after,
        added=[DossierDiffEntryOut(**e) for e in changes["added"]],
        removed=[DossierDiffEntryOut(**e) for e in changes["removed"]],
        changed=[DossierDiffEntryOut(**e) for e in changes["changed"]],
    )


# --- approval and execution (18 §4.9) ----------------------------------------------------------


async def _approval_out(
    db: DbDep, dossier: store.Dossier, items: list[store.Item]
) -> DossierApprovalOut:
    waiting = await store.approval_status(db, dossier)
    sha = None
    if dossier.approval_id is not None:
        found = await db.scalar(
            text("SELECT payload_sha256 FROM approvals WHERE id = :a"), {"a": dossier.approval_id}
        )
        sha = bytes(found).hex() if found is not None else None
    blockers = dossier_approval.blockers(dossier, items)
    if waiting == "pending":
        blockers = ["It already waits for its approval."]
    chosen = dossier_approval.strategy_of(dossier)
    strategy = strategies.by_id().get(chosen or "")
    return DossierApprovalOut(
        version=dossier.version,
        status=dossier.status,
        approval_id=dossier.approval_id,
        approval_status=waiting,
        payload_sha256=sha,
        can_submit=not blockers,
        blockers=blockers,
        strategy=chosen,
        strategy_name=strategy.name if strategy else None,
        steps=[DossierStepOut(**step) for step in dossier_approval.steps(items)],
        known_differences=[
            KnownDifferenceOut(**d) for d in dossier_approval.known_differences(items)
        ],
    )


@router.get("/projects/{project_id}/dossiers/{version}/approval", response_model=DossierApprovalOut)
async def dossier_approval_state(
    project_id: UUID, version: int, db: DbDep, principal: PrincipalDep
) -> DossierApprovalOut:
    """Whether this version can be submitted, what stands in the way, and what the approval
    covers: the strategy, the steps that follow the migration and the known differences."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        dossier = await _get(db, project_id, version)
        return await _approval_out(db, dossier, await store.items(db, dossier.id))


@router.post("/projects/{project_id}/dossiers/{version}/submit", response_model=DossierApprovalOut)
async def submit_dossier(
    project_id: UUID, version: int, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> DossierApprovalOut:
    """Ask for this version's approval (FR-TRN-12). A maintainer decides it in the inbox; until
    then the version cannot be changed. No migration starts from a dossier before it."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        dossier = await _get(db, project_id, version, lock=True)
        await _not_waiting(db, dossier)
        items = await store.items(db, dossier.id)
        blockers = dossier_approval.blockers(dossier, items)
        if blockers:
            raise conflict(
                "This version cannot be submitted yet. " + " ".join(blockers),
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        details = dossier_approval.details(dossier, items, project=access.project.name)
        approval_id = await approvals.request_transformation(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            title=f"Transformation dossier v{version}: {details['strategy']['name']}",
            details=details,
        )
        await store.set_approval(db, dossier.id, approval_id)
        await audit.record(
            db,
            action="transformation.submit",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=access.project.organization_id,
            project_id=project_id,
            target_type="approval",
            target_id=approval_id,
            details={"version": version, "strategy": details["strategy"]["id"]},
        )
        dossier = await _get(db, project_id, version)
        return await _approval_out(db, dossier, items)


@router.post(
    "/projects/{project_id}/dossiers/{version}/withdraw", response_model=DossierApprovalOut
)
async def withdraw_dossier(
    project_id: UUID, version: int, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> DossierApprovalOut:
    """Take a submitted version back to change it; the pending approval is cancelled."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        dossier = await _get(db, project_id, version, lock=True)
        if dossier.approval_id is None or not await approvals.withdraw(db, dossier.approval_id):
            raise conflict(
                f"Version {version} does not wait for an approval",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        await audit.record(
            db,
            action="transformation.withdraw",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=access.project.organization_id,
            project_id=project_id,
            target_type="approval",
            target_id=dossier.approval_id,
            details={"version": version},
        )
        return await _approval_out(db, dossier, await store.items(db, dossier.id))


ACTIVE_RUN = ("queued", "running", "paused", "waiting_approval", "budget_exhausted")


async def _dossier_runs(
    db: DbDep, dossier: store.Dossier
) -> tuple[ExecutionRunRefOut | None, dict[int, ExecutionRunRefOut]]:
    """The migration started from this dossier and the run of each step: the latest of each,
    preferring one that completed or is under way over one that failed."""
    rows = (
        await db.execute(
            text(
                "SELECT id, run_no, status, kind, params FROM execution_runs "
                "WHERE project_id = :p AND kind IN ('migrate','feature') AND ("
                "params -> 'migration' -> 'dossier' ->> 'id' = :d "
                "OR params -> 'dossier' ->> 'id' = :d) ORDER BY run_no"
            ),
            {"p": dossier.project_id, "d": str(dossier.id)},
        )
    ).all()
    migration: ExecutionRunRefOut | None = None
    steps: dict[int, ExecutionRunRefOut] = {}

    def better(old: ExecutionRunRefOut | None, new: ExecutionRunRefOut) -> bool:
        return old is None or old.status in {"failed", "cancelled"} or new.status == "completed"

    for row in rows:
        ref = ExecutionRunRefOut(run_id=row.id, run_no=row.run_no, status=row.status)
        if row.kind == "migrate":
            if better(migration, ref):
                migration = ref
            continue
        step = ((row.params or {}).get("dossier") or {}).get("step")
        if isinstance(step, int) and better(steps.get(step), ref):
            steps[step] = ref
    return migration, steps


async def _execution(db: DbDep, dossier: store.Dossier) -> DossierExecutionOut:
    items = await store.items(db, dossier.id)
    migration, runs = await _dossier_runs(db, dossier)
    approved = dossier.status == "approved"
    reason: str | None = None
    if not approved:
        reason = "The dossier is not approved."
    elif migration is not None and migration.status == "completed":
        reason = f"Run #{migration.run_no} migrated the application."
    elif migration is not None and migration.status in ACTIVE_RUN:
        reason = f"Run #{migration.run_no} is migrating it."
    can_migrate = approved and reason is None
    steps: list[ExecutionStepOut] = []
    earlier_done = migration is not None and migration.status == "completed"
    for step in dossier_approval.steps(items):
        run = runs.get(step["step"])
        why: str | None = None
        if not approved:
            why = "The dossier is not approved."
        elif run is not None and run.status == "completed":
            why = f"Built by run #{run.run_no}."
        elif run is not None and run.status in ACTIVE_RUN:
            why = f"Run #{run.run_no} is building it."
        elif not earlier_done:
            why = (
                "The migration comes first." if step["step"] == 1
                else "The step before it comes first."
            )  # fmt: skip
        steps.append(ExecutionStepOut(**step, run=run, can_start=why is None, reason=why))
        earlier_done = earlier_done and run is not None and run.status == "completed"
    asked = dossier_approval.migration(dossier, items)
    return DossierExecutionOut(
        version=dossier.version,
        approved=approved,
        strategy=dossier_approval.strategy_of(dossier),
        migration={k: v for k, v in asked.items() if k != "dossier"},
        migration_run=migration,
        can_migrate=can_migrate,
        reason=reason,
        steps=steps,
    )


@router.get(
    "/projects/{project_id}/dossiers/{version}/execution", response_model=DossierExecutionOut
)
async def dossier_execution(
    project_id: UUID, version: int, db: DbDep, principal: PrincipalDep
) -> DossierExecutionOut:
    """What the approved dossier builds, in order: the migration (parity with what exists), then
    one feature run per phase of approved requirements (FR-TRN-14)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        return await _execution(db, await _get(db, project_id, version))


@router.post(
    "/projects/{project_id}/dossiers/{version}/steps/{step}/start",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_step(
    project_id: UUID,
    version: int,
    step: int,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    """Start a step of the approved dossier: a ``feature`` run that builds the step's approved
    requirements on the migrated application. The run first records what the migrated code
    passes and is held to it at its final check, like any feature with a baseline."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        dossier = await _get(db, project_id, version, lock=True)
        plan = await _execution(db, dossier)
        found = next((s for s in plan.steps if s.step == step), None)
        if found is None:
            raise not_found()
        if not found.can_start:
            raise conflict(
                found.reason or "This step cannot start", ProblemCode.INVALID_STATE_TRANSITION
            )
        checkpoint = await db.scalar(
            text("SELECT current_version_id FROM projects WHERE id = :p"), {"p": project_id}
        )
        await budgets.require_room(
            db, organization_id=access.project.organization_id, project_id=project_id,
            approval_path=True,
        )  # fmt: skip
        items = await store.items(db, dossier.id)
        params: dict[str, Any] = {
            "prompt": dossier_approval.feature_brief(dossier, found.model_dump(), items),
            "constraints": [
                "Everything the migrated application does today keeps working: change only "
                "what these requirements ask for."
            ],
            "regression": {"suites": ["unit", "api", "integration"], "baseline": True},
            "base_version_id": str(checkpoint),
            "dossier": {"id": str(dossier.id), "version": dossier.version, "step": step,
                        "requirements": found.requirements},
        }  # fmt: skip
        run = await service.create_run(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            kind="feature",
            params=params,
            requested_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        await audit.record(
            db,
            action="transformation.step_start",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=access.project.organization_id,
            project_id=project_id,
            target_type="execution_run",
            target_id=run.id,
            details={"version": version, "step": step, "run_no": run.run_no},
        )
        return await run_out(db, run)
