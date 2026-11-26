"""The transformation dossier of an imported application (18 §6.2).

- ``GET /transformation/sections``: the sections a dossier can have, by depth, which of them
  this platform writes today, and whether web research is on (a search provider is configured).
- ``POST /projects/{id}/transform`` (``project:start_run``): start a ``transform`` run. It
  studies the project's current code and writes the project's next dossier version; it writes
  no code. The body gives the depth and the business context (all optional).
- ``GET /projects/{id}/dossiers``: every version, newest first, with its items counted.
- ``GET /projects/{id}/dossiers/{version}``: a version with its sections and current items.
- ``GET …/dossiers/{version}/document``: the dossier as Markdown.
- ``GET …/dossiers/{version}/items/{key}/history``: every revision of an item.
- ``PATCH …/dossiers/{version}/items/{key}`` (``project:approve_plan``): decide on an item
  (approve, reject, defer, or back to proposed), edit its text or class, or answer a question.
  An edit is a new revision; the answer names the sections the change made stale.
- ``POST …/dossiers/{version}/regenerate`` (``project:start_run``): a new version from this
  one, writing again the stale sections (or the ones named) and everything written from them.
- ``GET …/dossiers/{a}/diff/{b}``: what changed between two versions.

Reading needs ``project:view``. A dossier that is approved or superseded is read-only.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text

from aifp.agents import transform
from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.runs import IdempotencyKey, RunOut, run_out
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, field_error, not_found
from aifp.iam import audit
from aifp.iam.policy import ProjectPermission
from aifp.orchestrator import budgets, service
from aifp.projects.service import load_access, require
from aifp.transform import model, render, research, store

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


class DossierItemPatchOut(BaseModel):
    item: DossierItemOut
    stale_sections: list[str] = Field(description="sections this change made stale")


class DossierItemHistoryOut(BaseModel):
    items: list[DossierItemOut]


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
             per_section: dict[str, int] | None = None) -> dict[str, Any]:  # fmt: skip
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
        "editable": dossier.open,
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
            out.append(DossierOut(**_dossier(dossier, counts)))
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
    return DossierDetailOut(
        **_dossier(dossier, store.counts(items), _per_section(items)),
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
        current = await store.item(db, dossier.id, key)
        if current is None:
            raise not_found()
        if body.answer is not None and current.kind != "question":
            raise field_error("answer", "Only a question takes an answer", "invalid_value")
        stale: list[str] = []
        edits = body.title is not None or body.body_md is not None or body.item_class is not None
        if edits or body.answer is not None:
            edited = await store.edit(
                db, dossier, key, user_id=principal.user_id, title=body.title,
                body_md=body.body_md, item_class=body.item_class,
                data={"answer": body.answer} if body.answer is not None else None,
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
                     "revision": current.revision, "edited": edits or body.answer is not None,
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
