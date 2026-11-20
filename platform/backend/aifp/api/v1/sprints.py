"""Sprints of a phase (:mod:`aifp.requirements.sprints`, :mod:`aifp.orchestrator.sprints`).

- ``GET  /projects/{id}/scope/sprints?release=n``: the sprints of release ``n`` of the latest
  approved scope, each with its user stories (story, acceptance criteria, points) and, once the
  release's build is planned, the development tasks of each story and of the sprint, with their
  status and the sprint's checkpoint (``project:view``).
- ``POST /projects/{id}/scope/{scope_id}/sprints``: before the release's build starts, move
  stories between sprints (or back to the platform's plan), change the points a sprint holds, or
  plan everything again (``project:manage_sources``).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import Field

from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.schemas import RequestModel, ResponseModel
from aifp.core.db import tenant_transaction
from aifp.iam import audit
from aifp.iam.policy import ProjectPermission
from aifp.orchestrator import sprints as builds
from aifp.projects.service import load_access, require
from aifp.requirements import scope as scopes
from aifp.requirements import sprints as service

router = APIRouter(tags=["scope"])
DONE = frozenset({"completed", "skipped"})


class SprintTaskOut(ResponseModel):
    id: UUID
    key: str
    title: str
    role: str
    task_type: str
    status: str


class SprintStoryOut(ResponseModel):
    item_id: UUID
    requirement_id: UUID | None
    requirement_key: str | None
    title: str
    story: str
    module_key: str
    module_name: str
    size: str
    points: int
    priority: str
    acceptance: list[str]
    roles: list[str]
    pinned: bool = Field(description="A person put it in this sprint; else the platform did")
    tasks: list[SprintTaskOut] = Field(
        default_factory=list, description="The development tasks that build it"
    )


class SprintOut(ResponseModel):
    number: int
    points: int
    stories: list[SprintStoryOut]
    tasks: list[SprintTaskOut] = Field(
        default_factory=list,
        description="The sprint's other tasks: reviews, migrations, integration, documentation",
    )
    done: int = Field(default=0, description="Tasks of the sprint completed or skipped")
    total: int = Field(default=0, description="Tasks of the sprint")
    checkpoint: str | None = Field(
        default=None,
        description="The state of the checkpoint that validates the sprint (the run's final "
        "checkpoint for the last one): pending, running, debugging, passed, failed, or superseded "
        "(it failed, then a later checkpoint passed on code that includes the sprint's)",
    )


class SprintPlanOut(ResponseModel):
    scope_id: UUID | None
    release: int
    capacity: int = Field(description="Story points a sprint holds (S = 1, M = 2, L = 4)")
    capacity_chosen: bool = Field(
        default=False, description="A person set it; else it is sized to the phase"
    )
    editable: bool = Field(description="No build of this release has started")
    run_id: UUID | None = None
    run_no: int | None = None
    run_status: str | None = None
    foundation: list[SprintTaskOut] = Field(
        default_factory=list,
        description="Tasks before the first sprint: analysis, design, the starter kit",
    )
    sprints: list[SprintOut]


class SprintMoveIn(RequestModel):
    id: UUID = Field(description="The feature (scope item)")
    sprint_no: int | None = Field(
        default=None, ge=1, le=service.MAX_SPRINTS, description="None: the platform's plan"
    )


class SprintsIn(RequestModel):
    release: int = Field(ge=1, le=scopes.MAX_RELEASE)
    capacity: int | None = Field(default=None, ge=service.MIN_CAPACITY, le=service.MAX_CAPACITY)
    moves: list[SprintMoveIn] = Field(default_factory=list, max_length=500)
    reset: bool = Field(default=False, description="Plan every story of the release again")


def _task(t: builds.SprintTask) -> SprintTaskOut:
    return SprintTaskOut(
        id=t.id, key=t.key, title=t.title, role=t.role, task_type=t.task_type, status=t.status
    )


def _out(
    plan: service.SprintPlan | None, run: builds.ReleaseRun | None, release: int
) -> SprintPlanOut:
    if plan is None:
        return SprintPlanOut(
            scope_id=None, release=release, capacity=service.DEFAULT_CAPACITY, editable=False,
            sprints=[],
        )  # fmt: skip
    tasks = run.tasks if run is not None else []
    numbers = [s.number for s in plan.sprints]
    last = numbers[-1] if numbers else None
    attached: set[UUID] = set()
    sprints: list[SprintOut] = []
    for sprint in plan.sprints:
        stories = []
        for story in sprint.stories:
            own = [
                t
                for t in tasks
                if story.requirement_key and story.requirement_key in t.requirement_keys
            ]
            attached.update(t.id for t in own)
            stories.append(
                SprintStoryOut(
                    item_id=story.item_id,
                    requirement_id=story.requirement_id,
                    requirement_key=story.requirement_key,
                    title=story.title,
                    story=story.story,
                    module_key=story.module_key,
                    module_name=story.module_name,
                    size=story.size,
                    points=story.points,
                    priority=story.priority,
                    acceptance=story.acceptance,
                    roles=story.roles,
                    pinned=story.pinned,
                    tasks=[_task(t) for t in own],
                )
            )
        sprints.append(SprintOut(number=sprint.number, points=sprint.points, stories=stories))
    # The sprint's other tasks are the ones the build put in it and no story claims; a task
    # planned after the last sprint (none should be) counts in the last one.
    for i, out in enumerate(sprints):
        number = out.number
        others = [
            t
            for t in tasks
            if t.id not in attached
            and t.sprint is not None
            and t.sprint > builds.FOUNDATION
            and (t.sprint == number or (number == last and t.sprint > number))
        ]
        claimed = {x.id for s in out.stories for x in s.tasks}
        mine = [t for t in tasks if t.id in claimed] + others
        state = None
        if run is not None:
            state = run.checkpoints.get(
                "final" if number == last else builds.checkpoint_name(number)
            )
        sprints[i] = out.model_copy(
            update={
                "tasks": [_task(t) for t in others],
                "done": sum(1 for t in mine if t.status in DONE),
                "total": len(mine),
                "checkpoint": state,
            }
        )
    foundation = [
        _task(t)
        for t in tasks
        if t.id not in attached and (t.sprint is None or t.sprint == builds.FOUNDATION)
    ]
    return SprintPlanOut(
        scope_id=plan.scope_id,
        release=plan.release,
        capacity=plan.capacity,
        capacity_chosen=plan.capacity_chosen,
        editable=plan.editable,
        run_id=run.id if run else None,
        run_no=run.run_no if run else None,
        run_status=run.status if run else None,
        foundation=foundation,
        sprints=sprints,
    )


@router.get("/projects/{project_id}/scope/sprints", response_model=SprintPlanOut)
async def get_sprints(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    release: int = Query(default=1, ge=1, le=scopes.MAX_RELEASE),
) -> SprintPlanOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        plan = await service.for_release(db, project_id, release)
        run = await builds.release_run(db, project_id, release) if plan is not None else None
        return _out(plan, run, release)


@router.post("/projects/{project_id}/scope/{scope_id}/sprints", response_model=SprintPlanOut)
async def save_sprints(
    project_id: UUID,
    scope_id: UUID,
    body: SprintsIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> SprintPlanOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        plan = await service.save(
            db,
            access,
            scope_id,
            body.release,
            capacity=body.capacity,
            moves=[service.Move(m.id, m.sprint_no) for m in body.moves],
            reset=body.reset,
        )
        await audit.record(
            db,
            action="scope.plan_sprints",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=access.project.organization_id,
            project_id=project_id,
            target_type="project_scope",
            target_id=scope_id,
            details={
                "release": body.release,
                "moves": len(body.moves),
                "capacity": body.capacity,
                "reset": body.reset,
            },
        )
        return _out(plan, None, body.release)


__all__ = ["router"]
