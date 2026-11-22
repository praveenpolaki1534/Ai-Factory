"""Product scope routes: propose the whole product from the PRD, review it, approve features.

- ``GET  /projects/{id}/scope``: the latest proposal with its features and, per release, the
  selected features with rough tasks and cost (``project:view``). A proposed phase holds at most
  ``max_phase_features`` features (:mod:`aifp.requirements.phases`).
- ``POST /projects/{id}/scope/propose``: start a new proposal; the scope analyst runs in a
  worker (``project:manage_sources``). An open proposal is returned instead of a second one.
- ``POST /projects/{id}/scope/{scope_id}/approve``: the person's choices (selected, priority,
  release per feature); selected features become confirmed requirements. Open clarifying
  questions become recorded assumptions, and the specification's quality is checked at once
  and scored by a worker (``quality`` on the scope; it never blocks).
- ``GET  /projects/{id}/scope/questions``: the clarifying questions the requirements raise
  (ambiguities and unresolved conflicts), the open ones first (``project:view``).
- ``POST /projects/{id}/scope/questions/{question_id}/answer``: ``{option_id?, text?}``; the
  answer becomes a confirmed clarification on the requirement and the requirements are unified
  again (``project:manage_sources``). ``422`` for an unknown option or an empty answer, ``409``
  when the question is closed.
- ``POST /projects/{id}/scope/{scope_id}/releases``: after approval, plan the releases no build
  has started (``built_through`` and later): move features between them, or add one that was
  left out.
- ``POST /projects/{id}/scope/{scope_id}/requests``: a feature in the person's own words; the
  analyst checks it against the scope in a worker (:mod:`aifp.agents.scope_requests`): already
  there, added to a related feature, a new feature, or not a feature. ``GET
  /projects/{id}/scope/requests/{request_id}`` answers ``checking`` until it is ``done``.

A build of release ``n`` is started with ``POST /projects/{id}/execute`` and
``options.release = n`` (:mod:`aifp.api.v1.runs`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, status
from pydantic import Field
from sqlalchemy import text

from aifp.agents import scope as analyst
from aifp.agents import scope_requests as requests
from aifp.agents import specscore
from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.schemas import RequestModel, ResponseModel
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, field_error, not_found
from aifp.core.objectstore import ObjectStore
from aifp.iam import audit
from aifp.iam.policy import ProjectPermission
from aifp.projects.service import load_access, require
from aifp.requirements import phases, questions
from aifp.requirements import scope as service

router = APIRouter(tags=["scope"])


class ScopeItemOut(ResponseModel):
    id: UUID
    position: int
    module_key: str
    title: str
    story: str
    description: str
    roles: list[str]
    acceptance: list[str]
    tier: Literal["prd", "standard", "extra"]
    priority: str
    size: Literal["S", "M", "L"]
    rationale: str
    sources: int
    selected: bool
    release_no: int
    requirement_id: UUID | None


class ScopeOut(ResponseModel):
    id: UUID | None
    version: int | None
    status: str | None
    domain: str | None
    summary: str | None
    roles: list[dict[str, Any]]
    modules: list[dict[str, Any]]
    error: str | None
    cost_usd: str | None
    approved_at: datetime | None
    created_at: datetime | None
    items: list[ScopeItemOut]
    releases: dict[str, dict[str, Any]]
    built_through: int = Field(
        default=0,
        description="Releases 1..n are built or being built (0: none); their features stay where "
        "they are. The next phase to build is n + 1.",
    )
    max_phase_features: int = Field(
        default=phases.MAX_PHASE_FEATURES,
        description="The most features the platform proposes in one phase; a larger phase is "
        "split into consecutive phases when the proposal is stored",
    )
    quality: dict[str, Any] | None = Field(
        default=None,
        description="The approved specification's quality: status (pending, scored or "
        "checks_only), checks made without a model (no_acceptance, must_without_surface, "
        "unknown_roles), and once scored: scores (completeness, consistency, clarity, scope, "
        "feasibility; 0-10), overall and at most five gaps. Advice only: it blocks nothing",
    )


class ChoiceIn(RequestModel):
    id: UUID
    selected: bool
    priority: Literal["must", "should", "could", "wont"] | None = None
    release_no: int | None = Field(default=None, ge=1, le=service.MAX_RELEASE)


class ApproveIn(RequestModel):
    items: list[ChoiceIn] = Field(max_length=500)


class MoveIn(RequestModel):
    id: UUID
    release_no: int = Field(ge=1, le=service.MAX_RELEASE)


class ReleasesIn(RequestModel):
    items: list[MoveIn] = Field(min_length=1, max_length=500)


class FeatureRequestIn(RequestModel):
    text: str = Field(
        min_length=3,
        max_length=requests.MAX_REQUEST_CHARS,
        description="The feature in the person's own words",
    )
    release_no: int | None = Field(
        default=None,
        ge=1,
        le=service.MAX_RELEASE,
        description="Where to put it; a built release is not offered. None: the platform picks",
    )


class FeatureRequestOut(ResponseModel):
    id: int = Field(description="The request's id; ask for its outcome with it")
    status: Literal["checking", "done", "failed"]
    text: str | None = None
    action: Literal["exists", "extended", "added", "rejected"] | None = Field(
        default=None,
        description="exists: the scope has it (chosen if it was left out); extended: added to a "
        "related feature (or, when that one is built, a change in the next release); added: a "
        "new feature; rejected: not a feature of the product",
    )
    reason: str | None = None
    item_id: UUID | None = None
    title: str | None = None
    module_key: str | None = None
    release_no: int | None = None
    selected_now: bool = False
    added_acceptance: list[str] = Field(default_factory=list)
    extension_of: UUID | None = Field(
        default=None, description="The built feature this change extends"
    )
    extension_of_title: str | None = None
    error: str | None = None


_EMPTY = ScopeOut(
    id=None,
    version=None,
    status=None,
    domain=None,
    summary=None,
    roles=[],
    modules=[],
    error=None,
    cost_usd=None,
    approved_at=None,
    created_at=None,
    items=[],
    releases={},
)


def _out(scope: service.Scope | None, built: int = 0) -> ScopeOut:
    if scope is None:
        return _EMPTY
    return ScopeOut(
        id=scope.id,
        version=scope.version,
        status=scope.status,
        domain=scope.domain,
        summary=scope.summary,
        roles=scope.roles,
        modules=scope.modules,
        error=scope.error,
        cost_usd=scope.cost_usd,
        approved_at=scope.approved_at,
        created_at=scope.created_at,
        items=[
            ScopeItemOut(
                id=i.id,
                position=i.position,
                module_key=i.module_key,
                title=i.title,
                story=i.story,
                description=i.description,
                roles=i.roles,
                acceptance=i.acceptance,
                tier=i.tier,  # type: ignore[arg-type]
                priority=i.priority,
                size=i.size,  # type: ignore[arg-type]
                rationale=i.rationale,
                sources=len(i.source_refs),
                selected=i.selected,
                release_no=i.release_no,
                requirement_id=i.requirement_id,
            )
            for i in scope.items
        ],
        releases=service.totals(scope.items),
        built_through=built,
        quality=scope.quality,
    )


@router.get("/projects/{project_id}/scope", response_model=ScopeOut)
async def get_scope(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ScopeOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        scope = await service.latest(db, project_id)
        return _out(scope, await service.built_through(db, project_id))


@router.post(
    "/projects/{project_id}/scope/propose",
    response_model=ScopeOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def propose_scope(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ScopeOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        scope = await service.start(db, access, user_id=principal.user_id)
        if scope.status == "proposing":
            await analyst.request(
                db, organization_id=access.project.organization_id, scope_id=scope.id
            )
        return _out(scope, await service.built_through(db, project_id))


@router.post("/projects/{project_id}/scope/{scope_id}/approve", response_model=ScopeOut)
async def approve_scope(
    project_id: UUID, scope_id: UUID, body: ApproveIn, db: DbDep, principal: PrincipalDep
) -> ScopeOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        choices = [service.Choice(c.id, c.selected, c.priority, c.release_no) for c in body.items]
        approved = await service.approve(db, access, scope_id, choices, user_id=principal.user_id)
        # The approved specification is scored once, in a worker; nothing waits for it.
        await specscore.request(
            db, organization_id=access.project.organization_id, scope_id=scope_id
        )
        return _out(approved, await service.built_through(db, project_id))


class ScopeQuestionOption(ResponseModel):
    id: str
    label: str


class ScopeQuestionOut(ResponseModel):
    id: UUID
    kind: Literal["ambiguity", "conflict"]
    requirement_keys: list[str]
    question: str
    options: list[ScopeQuestionOption]
    default_option: str | None = Field(
        description="The suggested answer, when the requirement's note named alternatives"
    )
    note: str | None = Field(description="The analyst's note the question was made from")
    status: Literal["open", "answered", "assumed", "cancelled"]
    answer: dict[str, Any] | None = Field(
        description="answered: {option_id, text, clarification}; assumed: {assumption}"
    )
    answered_by: UUID | None
    answered_at: datetime | None
    created_at: datetime


class ScopeQuestionsOut(ResponseModel):
    items: list[ScopeQuestionOut]
    open: int


class ScopeAnswerIn(RequestModel):
    option_id: str | None = Field(default=None, pattern=r"^[a-z0-9_-]{1,40}$")
    text: str | None = Field(default=None, max_length=2000)


def _question(q: questions.Question) -> ScopeQuestionOut:
    default = q.context.get("default_option")
    note = q.context.get("note")
    return ScopeQuestionOut(
        id=q.id,
        kind=q.kind,  # type: ignore[arg-type]
        requirement_keys=q.requirement_keys,
        question=q.question,
        options=[ScopeQuestionOption(id=o["id"], label=o["label"]) for o in q.options],
        default_option=default if isinstance(default, str) else None,
        note=note if isinstance(note, str) else None,
        status=q.status,  # type: ignore[arg-type]
        answer=q.answer,
        answered_by=q.answered_by,
        answered_at=q.answered_at,
        created_at=q.created_at,
    )


@router.get("/projects/{project_id}/scope/questions", response_model=ScopeQuestionsOut)
async def list_scope_questions(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    status: Literal["open", "answered", "assumed", "cancelled"] | None = None,
) -> ScopeQuestionsOut:
    """The clarifying questions the requirements raise, the open ones first. They never block:
    approving the scope records the unanswered ones as assumptions."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        found = await questions.list_questions(
            db, project_id, statuses=(status,) if status else None
        )
        return ScopeQuestionsOut(
            items=[_question(q) for q in found],
            open=sum(1 for q in found if q.status == "open"),
        )


@router.post(
    "/projects/{project_id}/scope/questions/{question_id}/answer",
    response_model=ScopeQuestionOut,
)
async def answer_scope_question(
    project_id: UUID,
    question_id: UUID,
    body: ScopeAnswerIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> ScopeQuestionOut:
    """A person's answer becomes a confirmed clarification on the requirement (a conflict's
    answer keeps the chosen statement), and the requirements are unified again."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.MANAGE_SOURCES)
        try:
            answered = await questions.answer(
                db,
                organization_id=access.project.organization_id,
                project_id=project_id,
                question_id=question_id,
                option_id=body.option_id,
                text_=body.text,
                user_id=principal.user_id,
            )
        except questions.QuestionClosedError as exc:
            raise conflict(str(exc), ProblemCode.INVALID_STATE_TRANSITION) from None
        except questions.QuestionError as exc:
            raise field_error("option_id" if body.option_id else "text", str(exc)) from None
        except LookupError:
            raise not_found() from None
        await audit.record(
            db,
            action="requirement.question_answered",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=access.project.organization_id,
            project_id=project_id,
            target_type="requirement_question",
            target_id=question_id,
            details={
                "requirement_keys": answered.requirement_keys,
                "option_id": body.option_id,
                "has_text": bool(body.text),
            },
        )
        return _question(answered)


@router.post("/projects/{project_id}/scope/{scope_id}/releases", response_model=ScopeOut)
async def plan_releases(
    project_id: UUID, scope_id: UUID, body: ReleasesIn, db: DbDep, principal: PrincipalDep
) -> ScopeOut:
    """Move approved features between the releases no build has started, or add features that
    were left out (they become confirmed requirements in the release given)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        moves = [service.Move(m.id, m.release_no) for m in body.items]
        planned = await service.plan_releases(db, access, scope_id, moves)
        return _out(planned, await service.built_through(db, project_id))


@router.post(
    "/projects/{project_id}/scope/{scope_id}/requests",
    response_model=FeatureRequestOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_feature(
    project_id: UUID,
    scope_id: UUID,
    body: FeatureRequestIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> FeatureRequestOut:
    """A feature in the person's words, checked against the scope by the analyst in a worker:
    already there, an addition to a related feature, a new feature, or not a feature. Ask for
    the outcome with the returned id."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.MANAGE_SOURCES)
        scope = await service.lock_open(db, project_id, scope_id)
        if scope is None:
            raise conflict(
                "Only the latest proposed or approved scope takes feature requests",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        if body.release_no is not None and scope.status == "approved":
            built = await service.built_through(db, project_id)
            if body.release_no <= built:
                raise field_error(
                    "release_no",
                    f"Release {body.release_no} is built or being built: choose a release after "
                    f"{built}",
                )
        request_id = await requests.request(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            scope_id=scope_id,
            text_=body.text,
            release_no=body.release_no,
            user_id=principal.user_id,
        )
        if request_id is None:
            raise conflict("The same request is being sent; try again in a moment")
        await audit.record(
            db,
            action="scope.request_feature",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=access.project.organization_id,
            project_id=project_id,
            target_type="project_scope",
            target_id=scope_id,
            details={"request_id": request_id, "chars": len(body.text)},
        )
    return FeatureRequestOut(id=request_id, status="checking", text=" ".join(body.text.split()))


@router.get("/projects/{project_id}/scope/requests/{request_id}", response_model=FeatureRequestOut)
async def get_feature_request(
    project_id: UUID, request_id: int, request: Request, db: DbDep, principal: PrincipalDep
) -> FeatureRequestOut:
    """``checking`` while the analyst works; ``done`` with what it did; ``failed`` with why."""
    object_store: ObjectStore = request.app.state.object_store
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        job = (
            await db.execute(
                text(
                    "SELECT status, payload->>'text' AS words FROM jobs WHERE id = :id "
                    "AND job_type = :t AND payload->>'project_id' = :p"
                ),
                {"id": request_id, "t": requests.REQUEST_JOB, "p": str(project_id)},
            )
        ).one_or_none()
        org_id = access.project.organization_id
    outcome = await requests.stored_outcome(object_store, org_id, project_id, request_id)
    if outcome is None:
        if job is None:
            raise not_found()
        if job.status in {"failed", "dead", "cancelled"}:
            return FeatureRequestOut(
                id=request_id,
                status="failed",
                text=job.words,
                error="The check stopped before it finished; ask again",
            )
        return FeatureRequestOut(id=request_id, status="checking", text=job.words)
    action = outcome.get("action")
    if action not in {"exists", "extended", "added", "rejected"}:
        return FeatureRequestOut(
            id=request_id,
            status="failed",
            text=outcome.get("text"),
            error=str(outcome.get("error") or "The request could not be checked"),
        )
    return FeatureRequestOut.model_validate(
        {**outcome, "id": request_id, "status": "done", "error": None}
    )


__all__ = ["router"]
