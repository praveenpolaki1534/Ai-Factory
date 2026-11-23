"""/api/v1/projects/{project_id}/runs and /tasks (13 §2.10, §2.11).

Read endpoints need ``project:view``; cancel, pause, resume and task retry need
``project:control_run`` (editors and maintainers). Control endpoints answer ``202`` with the run
or task as it is now: the orchestrator applies the request on its next tick.

Starting runs (13 §2.9) needs ``project:start_run``: ``/plan`` creates a plan-only run (the
planner stores a validated graph and the run completes); ``/execute`` creates a ``build`` run
from a completed plan run (``plan_run_id``, else the latest one) or, given a prompt or documents,
plans and builds end to end. ``Idempotency-Key`` returns the same run for a repeated request.
``/analyze`` arrives with a later slice; the timeline, task diffs and artifacts are in
:mod:`aifp.api.v1.run_views`. ``POST /tasks/{id}/skip`` (``project:skip_task``, maintainers) ends
a task that is not running as ``skipped``; a mandatory one needs ``force`` and a ``reason``
(``422`` otherwise), a running one is ``409``. Skips are audited as ``task.skip``.

``/execute`` takes ``options`` (``skip_plan_approval``, ``max_parallel_tasks``) and ``budget_usd``
(13 §2.9): a run-level budget under the project's, at most what the project has left (``422``),
with the project's policy. Skipping plan approval is ``409 approval_required`` when the project or
organization settings require it explicitly. Runs show their ``budget``: the run's limit (or
``null`` when the project's budget applies) and what the run has spent.

Budgets (07 §7.6): starting a run is ``402 budget_exhausted`` when a budget it would spend from is
used up with no approval path (policy ``stop``, or the organization's budget); a used-up project
budget whose policy asks for approval lets the run start and ask. Resuming a ``budget_exhausted``
run is ``402`` until the budget is raised. Resuming a run that has made its model calls
(``max_llm_calls_per_run``, 07 §7.7) is ``409`` until the project's limit is raised, and so is
resuming a run paused at a role's tokens (``max_tokens_per_agent_role``, 07 §7.2) until that
role's limit covers what the refused call needed. Runs show ``paused_reason`` (``user``,
``budget``, ``call_limit``, ``role_token_limit``), ``llm_calls``, and in ``summary.paused_limit``
the limit that paused them.

``GET /runs/{id}/progress`` says what the run is doing in plain language: its stage (planning,
building sprint n of m, a checkpoint validating or in fix round c of 5 with what is failing, the
readiness review after a delivery, how it ended), its task counts and an estimate of the time
left (:mod:`aifp.orchestrator.progress`). A debugging task a checkpoint inserted is the
platform's to manage: its checkpoint runs again when it ends and starts the next fix round by
itself, so retrying it is ``409`` with that explanation.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select, text

from aifp.agents import modernize
from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.registry import MoneyOut
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, field_error
from aifp.core.objectstore import ObjectStore, ObjectStoreError
from aifp.iam import audit
from aifp.iam.policy import ProjectPermission
from aifp.integrations import service as integrations
from aifp.llm import budget as budget_manager
from aifp.orchestrator import approvals, budgets, guards, readiness, service
from aifp.orchestrator import estimate as cost_estimate
from aifp.orchestrator import progress as run_progress
from aifp.orchestrator.models import ExecutionRun, ExecutionTask, TaskDependency
from aifp.orchestrator.plan import PlanRejectedError, validate
from aifp.orchestrator.sprints import sprint_of_task
from aifp.orchestrator.states import NON_TERMINAL_RUN, TERMINAL_TASK
from aifp.projects.service import load_access, require
from aifp.requirements import scope as product_scope

router = APIRouter(tags=["runs"])

RunStatusName = Literal[
    "queued",
    "running",
    "paused",
    "waiting_approval",
    "completed",
    "failed",
    "cancelled",
    "budget_exhausted",
]
TaskStatusName = Literal[
    "pending",
    "ready",
    "running",
    "waiting",
    "retrying",
    "completed",
    "failed",
    "blocked",
    "cancelled",
    "skipped",
]


class RunBudgetOut(BaseModel):
    limit_usd: MoneyOut | None  # the run's own cap; None when the project's budget applies
    spent_usd: MoneyOut
    inherits_from: Literal["run", "project"]


class RunEstimateOut(BaseModel):
    """What the plan was expected to cost when it was made (07 §11.4): a range from the
    organization's past task costs, or from default figures while there are none."""

    p25_usd: MoneyOut
    p50_usd: MoneyOut
    p75_usd: MoneyOut
    basis: Literal["history", "defaults"]
    tasks: int
    samples: int


class RunForecastOut(BaseModel):
    """Where an active run is heading (07 §11.4): its spend plus what its unfinished tasks are
    expected to cost, per task from the plan's estimate (``plan``) or, for a run planned before
    estimates, the run's own average per completed task (``run``)."""

    p25_usd: MoneyOut
    p50_usd: MoneyOut
    p75_usd: MoneyOut
    remaining_tasks: int
    basis: Literal["plan", "run"]


class RunOut(BaseModel):
    id: UUID
    project_id: UUID
    run_no: int
    kind: str
    status: RunStatusName
    phase: str | None
    release: int | None = Field(
        default=None, description="The scope phase a phase build builds (1 is the MVP); else null"
    )
    failure_reason: str | None
    cancel_reason: str | None
    trigger: str
    requested_by: UUID | None
    plan_version: int
    git_branch: str | None
    parent_run_id: UUID | None
    cancel_requested_at: datetime | None
    pause_requested_at: datetime | None
    pause_mode: str | None
    paused_reason: str | None
    llm_calls: int
    budget: RunBudgetOut
    estimate: RunEstimateOut | None = None
    forecast: RunForecastOut | None = None  # active runs only
    summary: dict[str, Any]
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class RunListOut(BaseModel):
    items: list[RunOut]


class TaskOut(BaseModel):
    id: UUID
    run_id: UUID
    key: str
    role: str
    task_type: str
    title: str
    status: TaskStatusName
    wait_reason: str | None
    blocked_reason: str | None
    priority: int
    critical_path: int
    owned_paths: list[str]
    gates: list[str]
    requirement_keys: list[str]
    is_mandatory: bool
    attempt_count: int
    max_attempts: int
    retry_at: datetime | None
    inserted_cause: str
    started_at: datetime | None
    completed_at: datetime | None
    sprint: int | None = Field(
        default=None,
        description="The sprint of the release the task belongs to (0: the foundation before "
        "the first sprint); None outside a release built in sprints",
    )


class TaskDetailOut(TaskOut):
    spec: dict[str, Any]
    read_paths: list[str]
    condition: dict[str, Any] | None
    estimate: dict[str, Any] | None
    tier_hint: str | None
    infra_retry_count: int
    base_commit: str | None
    merged_commit: str | None
    last_error: dict[str, Any] | None
    depends_on: list[UUID]
    attempts: list[dict[str, Any]] = Field(
        default_factory=list, description="Agent executions arrive with the agent runtime (E3.3)."
    )


class TaskListOut(BaseModel):
    run_id: UUID | None
    items: list[TaskOut]


class PlanEdgeOut(BaseModel):
    from_task: UUID = Field(serialization_alias="from")
    to_task: UUID = Field(serialization_alias="to")
    kind: str


class PlanOut(BaseModel):
    plan_version: int
    nodes: list[TaskOut]
    edges: list[PlanEdgeOut]
    checkpoints: list[dict[str, Any]]
    notes: list[str]


class TaskCountsOut(BaseModel):
    done: int = Field(description="Completed or skipped")
    running: int
    left: int = Field(description="Not started yet, ready, waiting or retrying")
    stopped: int = Field(description="Failed, blocked or cancelled")
    total: int


class CheckpointProgressOut(BaseModel):
    name: str
    label: str = Field(description="'Final check', 'Sprint 2 check'...")
    status: str
    round: int = Field(description="Fix rounds started since the run was (last) continued")
    max_rounds: int
    failing: list[str] = Field(description="What the last failed check found, one line a gate")


class TimeLeftOut(BaseModel):
    seconds: int
    samples: int = Field(description="The finished tasks the estimate is drawn from")
    is_estimate: Literal[True] = True
    note: str


class RunProgressOut(BaseModel):
    """What the run is doing, in plain language (:mod:`aifp.orchestrator.progress`)."""

    run_id: UUID
    run_no: int
    status: RunStatusName
    stage: Literal[
        "queued",
        "planning",
        "building",
        "checking",
        "fixing",
        "readiness",
        "waiting",
        "paused",
        "done",
        "failed",
        "cancelled",
    ]
    headline: str = Field(
        description="One line, e.g. 'Final check, fix round 1 of 5: REQ-0016 story failing'"
    )
    detail: str | None
    tasks: TaskCountsOut
    sprint: int | None = Field(description="The sprint being built (0: the foundation)")
    sprints: int | None = Field(description="The release's last sprint")
    checkpoint: CheckpointProgressOut | None
    time_left: TimeLeftOut | None = Field(
        description="An estimate from the finished tasks' durations; None without enough of them"
    )
    managed_tasks: list[str] = Field(
        description="Keys of the debugging tasks the platform manages: they are never retried "
        "by hand"
    )


class CancelIn(RequestModel):
    reason: str | None = Field(default=None, max_length=500)


class PauseIn(RequestModel):
    mode: Literal["soft", "now"] = "soft"


class PlanIn(RequestModel):
    prompt: str | None = Field(default=None, max_length=20_000)
    document_ids: list[UUID] | None = Field(default=None, max_length=200)


class AnalyzeIn(RequestModel):
    prompt: str | None = Field(default=None, max_length=20_000)
    document_ids: list[UUID] | None = Field(default=None, max_length=200)
    include_repository: bool = False


class ExecuteOptions(RequestModel):
    skip_plan_approval: bool = False
    max_parallel_tasks: int | None = Field(default=None, ge=1, le=16)
    # Build this release of the approved product scope (aifp.requirements.scope): the
    # confirmed features of releases 1..n become the run's request.
    release: int | None = Field(default=None, ge=1, le=9)


class ExecuteIn(RequestModel):
    plan_run_id: UUID | None = None
    prompt: str | None = Field(default=None, max_length=20_000)
    document_ids: list[UUID] | None = Field(default=None, max_length=200)
    options: ExecuteOptions | None = None
    budget_usd: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=6)


RegressionSuite = Literal["unit", "api", "integration"]


def _default_suites() -> list[RegressionSuite]:
    return ["unit"]


class RegressionIn(RequestModel):
    """``require_baseline_pass``: record what the untouched code passes before planning (the
    baseline) and hold the changed code to it. Unset, it follows the project: an ``extend``
    project's code was imported, never validated by a platform run, so its features always
    start with a baseline (17 §5.2)."""

    suites: list[RegressionSuite] = Field(
        default_factory=_default_suites, min_length=1, max_length=3
    )
    require_baseline_pass: bool | None = None


class FeatureIn(RequestModel):
    description: str = Field(min_length=1, max_length=20_000)
    document_ids: list[UUID] | None = Field(default=None, max_length=200)
    constraints: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(
        default_factory=list, max_length=20
    )
    regression: RegressionIn = Field(default_factory=RegressionIn)
    external_item_ids: list[UUID] = Field(
        default_factory=list,
        max_length=20,
        description="Items pulled from the project's bound project-management tool that this "
        "feature builds (17 §6): their stories plan it, and their status follows the run",
    )


class FrameworkUpgradeIn(RequestModel):
    target: str | None = Field(default=None, min_length=1, max_length=80)


class DependencyUpgradeIn(RequestModel):
    allow_major: bool = False


class ImproveTestingIn(RequestModel):
    target_line_coverage_pct: int | None = Field(default=None, ge=1, le=100)


class ModernizeOptionsIn(RequestModel):
    framework_upgrade: FrameworkUpgradeIn | None = None
    dependency_upgrade: DependencyUpgradeIn | None = None
    improve_testing: ImproveTestingIn | None = None


class ModernizeIn(RequestModel):
    operations: list[modernize.Operation] = Field(min_length=1, max_length=13)
    # Relative path patterns the run may change, such as `app/**`; all of the code when omitted.
    scope_paths: list[Annotated[str, Field(min_length=1, max_length=200)]] | None = Field(
        default=None, max_length=20
    )
    options: ModernizeOptionsIn | None = None
    notes: str | None = Field(default=None, max_length=20_000)
    document_ids: list[UUID] | None = Field(default=None, max_length=200)


# A path pattern inside the project: no absolute path, no `..`, glob characters allowed.
_SCOPE_PATH = re.compile(r"[A-Za-z0-9_.*?/{},\[\] -]+")


IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=200)]


TestSuite = Literal["unit", "api", "integration", "frontend", "e2e", "accessibility", "performance"]
# suite -> the gate that runs it (08 §B2). `unit` runs every stack's unit tests.
SUITE_GATES: dict[str, str] = {
    "unit": "unit_tests",
    "api": "api_tests",
    "integration": "integration_tests",
    # The stories in a browser; the run records them as a demo (aifp.gates.e2e).
    "e2e": "e2e_tests",
    # The built web app audited in a browser (aifp.gates.webaudit): one audit serves both.
    "accessibility": "accessibility",
    "performance": "performance",
}
SUITES_NOT_BUILT: dict[str, str] = {
    "frontend": "The frontend's unit tests run with the unit suite; there is no separate one",
}


class TestRunIn(RequestModel):
    suites: list[TestSuite] = Field(min_length=1, max_length=7)
    ref: Literal["head"] = "head"


def _params(prompt: str | None, document_ids: list[UUID] | None) -> dict[str, Any]:
    params: dict[str, Any] = {}
    if prompt and prompt.strip():
        params["prompt"] = prompt.strip()
    if document_ids is not None:
        params["document_ids"] = [str(d) for d in document_ids]
    return params


class SkipIn(RequestModel):
    force: bool = False
    reason: str | None = Field(default=None, min_length=1, max_length=2000)


class RetryIn(RequestModel):
    tier_hint: Literal["t1_light", "t2_balanced", "t3_reasoning"] | None = None
    note: str | None = Field(default=None, max_length=2000)


_NO_SPEND = RunBudgetOut(limit_usd=None, spent_usd=Decimal(0), inherits_from="project")


async def _budgets(db: DbDep, runs: Sequence[ExecutionRun]) -> dict[UUID, RunBudgetOut]:
    """Each run's own limit and its settled spend, in one query (13 §2 Run ``budget``)."""
    if not runs:
        return {}
    rows = await db.execute(
        text(
            "SELECT r.id, b.limit_usd, (SELECT COALESCE(sum(c.amount_usd), 0) FROM cost_records c "
            "WHERE c.run_id = r.id AND c.kind = 'settlement') AS spent "
            "FROM execution_runs r LEFT JOIN budgets b ON b.scope_type = 'run' "
            "AND b.scope_id = r.id WHERE r.id = ANY(:ids)"
        ),
        {"ids": [r.id for r in runs]},
    )
    return {
        row.id: RunBudgetOut(
            limit_usd=row.limit_usd,
            spent_usd=Decimal(row.spent),
            inherits_from="run" if row.limit_usd is not None else "project",
        )
        for row in rows
    }


async def run_out(db: DbDep, run: ExecutionRun) -> RunOut:
    """A run as the API serves it, for the other modules that start runs (migrations)."""
    return await _out(db, run)


async def _out(db: DbDep, run: ExecutionRun) -> RunOut:
    await db.flush()
    return _run(run, (await _budgets(db, [run])).get(run.id, _NO_SPEND))


def _estimate(value: dict[str, Any] | None) -> RunEstimateOut | None:
    """The stored estimate, or None for runs planned before estimates (or a malformed one)."""
    if not value:
        return None
    try:
        return RunEstimateOut.model_validate(value)
    except ValidationError:
        return None


def _forecast(run: ExecutionRun, spent: Decimal) -> RunForecastOut | None:
    """The remaining-to-completion figure of an active run, from the tick's task counts."""
    if run.status not in {s.value for s in NON_TERMINAL_RUN}:
        return None
    counts = ((run.summary or {}).get("tasks") or {}).get("by_status") or {}
    if not counts:
        return None  # not planned yet
    finished = {s.value for s in TERMINAL_TASK}
    remaining = sum(int(n) for status, n in counts.items() if status not in finished)
    completed = int(counts.get("completed") or 0)
    figures = cost_estimate.to_completion(
        run.estimate, spent, completed=completed, remaining=remaining
    )
    return RunForecastOut.model_validate(figures) if figures else None


def _release(run: ExecutionRun) -> int | None:
    """The scope phase a phase build builds (``params.release``), so the scope page can say which
    phases are built, building or stopped."""
    value = (run.params or {}).get("release") if run.kind == "build" else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _run(run: ExecutionRun, budget: RunBudgetOut = _NO_SPEND) -> RunOut:
    return RunOut(
        id=run.id,
        project_id=run.project_id,
        run_no=run.run_no,
        kind=run.kind,
        status=run.status,  # type: ignore[arg-type]
        phase=run.phase,
        release=_release(run),
        failure_reason=run.failure_reason,
        cancel_reason=run.cancel_reason,
        trigger=run.trigger,
        requested_by=run.requested_by,
        plan_version=run.plan_version,
        git_branch=run.git_branch,
        parent_run_id=run.parent_run_id,
        cancel_requested_at=run.cancel_requested_at,
        pause_requested_at=run.pause_requested_at,
        pause_mode=run.pause_mode,
        paused_reason=run.paused_reason,
        llm_calls=run.llm_calls,
        budget=budget,
        estimate=_estimate(run.estimate),
        forecast=_forecast(run, budget.spent_usd),
        summary=run.summary or {},
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _task_fields(task: ExecutionTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "run_id": task.run_id,
        "key": task.task_key,
        "role": task.role,
        "task_type": task.task_type,
        "title": task.title,
        "status": task.status,
        "wait_reason": task.wait_reason,
        "blocked_reason": task.blocked_reason,
        "priority": task.priority,
        "critical_path": task.critical_path,
        "owned_paths": list(task.owned_paths),
        "gates": list(task.gates),
        "requirement_keys": list(task.requirement_keys),
        "is_mandatory": task.is_mandatory,
        "attempt_count": task.attempt_count,
        "max_attempts": task.max_attempts,
        "retry_at": task.retry_at,
        "inserted_cause": task.inserted_cause,
        "started_at": task.started_at,
        "completed_at": task.completed_at,
        "sprint": sprint_of_task(task.spec if isinstance(task.spec, dict) else None),
    }


def _plan_order(task: ExecutionTask) -> tuple[int, str]:
    """Plan order: tasks inserted together share ``created_at``, so use their plan sequence."""
    seq = task.spec.get("seq") if isinstance(task.spec, dict) else None
    return (seq if isinstance(seq, int) else 1_000_000, task.task_key)


def _task(task: ExecutionTask) -> TaskOut:
    return TaskOut(**_task_fields(task))


async def _task_detail(db: DbDep, task: ExecutionTask) -> TaskDetailOut:
    upstream = await db.scalars(
        select(TaskDependency.depends_on_task_id).where(TaskDependency.task_id == task.id)
    )
    return TaskDetailOut(
        **_task_fields(task),
        spec=task.spec,
        read_paths=list(task.read_paths),
        condition=task.condition,
        estimate=task.estimate,
        tier_hint=task.tier_hint,
        infra_retry_count=task.infra_retry_count,
        base_commit=task.base_commit,
        merged_commit=task.merged_commit,
        last_error=task.last_error,
        depends_on=list(upstream),
    )


async def _access(
    db: DbDep, user_id: UUID, project_id: UUID, permission: ProjectPermission
) -> None:
    access = await load_access(db, user_id=user_id, project_id=project_id)
    require(access, permission)


@router.get("/projects/{project_id}/runs", response_model=RunListOut)
async def list_runs(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    kind: str | None = None,
    status_filter: Annotated[RunStatusName | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> RunListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        query = select(ExecutionRun).where(ExecutionRun.project_id == project_id)
        if kind is not None:
            query = query.where(ExecutionRun.kind == kind)
        if status_filter is not None:
            query = query.where(ExecutionRun.status == status_filter)
        runs = list(await db.scalars(query.order_by(ExecutionRun.run_no.desc()).limit(limit)))
        spent = await _budgets(db, runs)
        return RunListOut(items=[_run(r, spent.get(r.id, _NO_SPEND)) for r in runs])


@router.get("/projects/{project_id}/runs/{run_id}", response_model=RunOut)
async def get_run(project_id: UUID, run_id: UUID, db: DbDep, principal: PrincipalDep) -> RunOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        return await _out(db, await service.get_run(db, project_id, run_id))


@router.get(
    "/projects/{project_id}/runs/{run_id}/plan",
    response_model=PlanOut,
    response_model_by_alias=True,
)
async def get_plan(project_id: UUID, run_id: UUID, db: DbDep, principal: PrincipalDep) -> PlanOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        run = await service.get_run(db, project_id, run_id)
        tasks = await db.scalars(
            select(ExecutionTask)
            .where(ExecutionTask.run_id == run.id)
            .order_by(ExecutionTask.created_at, ExecutionTask.id)
        )
        edges = await db.execute(
            select(
                TaskDependency.depends_on_task_id, TaskDependency.task_id, TaskDependency.kind
            ).where(TaskDependency.run_id == run.id)
        )
        plan = run.plan or {}
        return PlanOut(
            plan_version=run.plan_version,
            nodes=[_task(t) for t in sorted(tasks, key=_plan_order)],
            edges=[PlanEdgeOut(from_task=e[0], to_task=e[1], kind=e[2]) for e in edges],
            checkpoints=list(plan.get("checkpoints", [])),
            notes=list(plan.get("notes", [])),
        )


@router.get("/projects/{project_id}/runs/{run_id}/progress", response_model=RunProgressOut)
async def get_run_progress(
    project_id: UUID, run_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> RunProgressOut:
    """What the run is doing now, in plain language, with its task counts and an estimate of the
    time left. A completed delivery also says how its production readiness review is going."""
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        run = await service.get_run(db, project_id, run_id)
        tasks = list(await db.scalars(select(ExecutionTask).where(ExecutionTask.run_id == run.id)))
    state = None
    if run.status == "completed" and run.kind in readiness.LOOP_KINDS:
        store: ObjectStore | None = getattr(request.app.state, "object_store", None)
        if store is not None:
            try:
                state = await readiness.load_state(store, run.organization_id, project_id)
            except ObjectStoreError:
                state = None  # the stage then reads "Done", without the review
    found = run_progress.describe(run, tasks, readiness_state=state)
    counts = found.counts
    return RunProgressOut(
        run_id=run.id,
        run_no=run.run_no,
        status=run.status,  # type: ignore[arg-type]
        stage=found.stage,  # type: ignore[arg-type]
        headline=found.headline,
        detail=found.detail,
        tasks=TaskCountsOut(
            done=counts.done,
            running=counts.running,
            left=counts.left,
            stopped=counts.stopped,
            total=counts.total,
        ),
        sprint=found.sprint,
        sprints=found.sprints,
        checkpoint=(
            CheckpointProgressOut(
                name=found.checkpoint.name,
                label=found.checkpoint.label,
                status=found.checkpoint.status,
                round=found.checkpoint.round,
                max_rounds=found.checkpoint.max_rounds,
                failing=found.checkpoint.failing,
            )
            if found.checkpoint is not None
            else None
        ),
        time_left=(
            TimeLeftOut(
                seconds=found.estimate.seconds,
                samples=found.estimate.samples,
                note=found.estimate.note,
            )
            if found.estimate is not None
            else None
        ),
        managed_tasks=found.managed_tasks,
    )


@router.post(
    "/projects/{project_id}/runs/{run_id}/cancel",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def cancel_run(
    project_id: UUID, run_id: UUID, body: CancelIn, db: DbDep, principal: PrincipalDep
) -> RunOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.CONTROL_RUN)
        run = await service.get_run(db, project_id, run_id, lock=True)
        return await _out(db, await service.request_cancel(db, run, body.reason))


@router.post(
    "/projects/{project_id}/runs/{run_id}/pause",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def pause_run(
    project_id: UUID, run_id: UUID, body: PauseIn, db: DbDep, principal: PrincipalDep
) -> RunOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.CONTROL_RUN)
        run = await service.get_run(db, project_id, run_id, lock=True)
        return await _out(db, await service.request_pause(db, run, now_mode=body.mode == "now"))


@router.post(
    "/projects/{project_id}/runs/{run_id}/resume",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def resume_run(project_id: UUID, run_id: UUID, db: DbDep, principal: PrincipalDep) -> RunOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.CONTROL_RUN)
        run = await service.get_run(db, project_id, run_id, lock=True)
        if run.status in service.CONTINUABLE_RUN:
            # A failed or cancelled run with a plan carries on with what it built (its plan,
            # run branch and completed tasks) instead of a new run that starts over.
            return await _out(db, await service.continue_run(db, run))
        if run.status == "budget_exhausted":
            await budgets.require_room(
                db, organization_id=run.organization_id, project_id=project_id, run=run
            )
        if run.status in {"paused", "budget_exhausted"}:
            await guards.require_calls_left(db, run)
            await guards.require_role_tokens_left(db, run)
        return await _out(db, await service.resume(db, run))


@router.get("/projects/{project_id}/tasks", response_model=TaskListOut)
async def list_tasks(
    project_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    run_id: UUID | None = None,
    status_filter: Annotated[TaskStatusName | None, Query(alias="status")] = None,
    role: str | None = None,
) -> TaskListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        if run_id is None:  # the active run, else the latest one
            run_id = await db.scalar(
                select(ExecutionRun.id)
                .where(ExecutionRun.project_id == project_id)
                .order_by(
                    ExecutionRun.status.in_([s.value for s in NON_TERMINAL_RUN]).desc(),
                    ExecutionRun.run_no.desc(),
                )
                .limit(1)
            )
        if run_id is None:
            return TaskListOut(run_id=None, items=[])
        query = select(ExecutionTask).where(
            ExecutionTask.project_id == project_id, ExecutionTask.run_id == run_id
        )
        if status_filter is not None:
            query = query.where(ExecutionTask.status == status_filter)
        if role is not None:
            query = query.where(ExecutionTask.role == role)
        tasks = await db.scalars(
            query.order_by(ExecutionTask.priority.desc(), ExecutionTask.created_at).limit(500)
        )
        return TaskListOut(run_id=run_id, items=[_task(t) for t in tasks])


@router.get("/projects/{project_id}/tasks/{task_id}", response_model=TaskDetailOut)
async def get_task(
    project_id: UUID, task_id: UUID, db: DbDep, principal: PrincipalDep
) -> TaskDetailOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.VIEW)
        return await _task_detail(db, await service.get_task(db, project_id, task_id))


@router.post(
    "/projects/{project_id}/tasks/{task_id}/retry",
    response_model=TaskDetailOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_task(
    project_id: UUID, task_id: UUID, body: RetryIn, db: DbDep, principal: PrincipalDep
) -> TaskDetailOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        await _access(db, principal.user_id, project_id, ProjectPermission.CONTROL_RUN)
        # No task lock here: retry_task locks the run first, like the tick (no lock-order cycle).
        task = await service.get_task(db, project_id, task_id)
        if run_progress.is_platform_managed(task):
            raise conflict(
                "The platform manages this fix: when it ends, the check runs again and starts a "
                "new round by itself, so it is never retried by hand",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        task = await service.retry_task(db, task, tier_hint=body.tier_hint, note=body.note)
        return await _task_detail(db, task)


@router.post("/projects/{project_id}/tasks/{task_id}/skip", response_model=TaskDetailOut)
async def skip_task(
    project_id: UUID,
    task_id: UUID,
    body: SkipIn,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> TaskDetailOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.SKIP_TASK)
        task = await service.get_task(db, project_id, task_id)
        old = task.status
        task = await service.skip_task(db, task, reason=body.reason, force=body.force)
        await audit.record(
            db,
            action="task.skip",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=access.project.organization_id,
            project_id=project_id,
            target_type="task",
            target_id=task.id,
            details={
                "task_key": task.task_key,
                "from": old,
                "forced": body.force,
                "mandatory": task.is_mandatory,
                "reason": (body.reason or "")[:500],
            },
        )
        return await _task_detail(db, task)


@router.post(
    "/projects/{project_id}/analyze", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED
)
async def start_analyze(
    project_id: UUID,
    body: AnalyzeIn,
    db: DbDep,
    principal: PrincipalDep,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    """Start an ``analyze`` run: the prompt is stored as a document, the selected documents
    (all of them when ``document_ids`` is null) are ingested, their requirements extracted and
    unified. With ``include_repository`` the imported source is read into the AppModel too
    (stored as the run's ``source_analysis`` report); documents are then optional. The outcome
    is the run's ``summary.analysis``."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        params = _params(body.prompt, body.document_ids)
        if body.include_repository:
            # P5: the imported source is read into the AppModel (aifp.analysis).
            imported = await db.scalar(
                text(
                    "SELECT count(*) FROM project_sources WHERE project_id = :p "
                    "AND status = 'imported'"
                ),
                {"p": project_id},
            )
            if not imported:
                raise field_error(
                    "include_repository", "Import the project's source first", "missing_input"
                )
            params["include_repository"] = True
        if "prompt" not in params and not body.include_repository:
            usable = await db.scalar(
                text(
                    "SELECT count(*) FROM project_documents WHERE project_id = :p "
                    "AND deleted_at IS NULL AND duplicate_of_id IS NULL "
                    "AND status NOT IN ('failed', 'rejected') "
                    "AND (CAST(:ids AS uuid[]) IS NULL OR id = ANY(CAST(:ids AS uuid[])))"
                ),
                {"p": project_id, "ids": params.get("document_ids")},
            )
            if not usable:
                raise field_error("prompt", "Give a prompt or upload documents", "missing_input")
        await budgets.require_room(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            approval_path=True,
        )
        run = await service.create_run(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            kind="analyze",
            params=params,
            requested_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        return await _out(db, run)


@router.post(
    "/projects/{project_id}/plan", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED
)
async def start_plan(
    project_id: UUID,
    body: PlanIn,
    db: DbDep,
    principal: PrincipalDep,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        await budgets.require_room(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            approval_path=True,
        )
        run = await service.create_run(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            kind="plan",
            params=_params(body.prompt, body.document_ids),
            requested_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        return await _out(db, run)


@router.post(
    "/projects/{project_id}/features", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED
)
async def start_feature(
    project_id: UUID,
    body: FeatureIn,
    db: DbDep,
    principal: PrincipalDep,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    """Start a ``feature`` run (13 §2.17): the planner gets the existing codebase and must put
    an impact analysis before any change; the final checkpoint runs the regression suites. The
    project needs a checkpoint to add to: a validated build, or an imported repository. With a
    baseline (``regression.require_baseline_pass``, always for an ``extend`` project) the run
    first records what the untouched code passes and the final checkpoint holds the changed code
    to it, like a modernize run. The plan waits for approval by default."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        extend = access.project.mode == "extend"
        baseline = (
            extend
            if body.regression.require_baseline_pass is None
            else body.regression.require_baseline_pass
        )
        checkpoint = await db.scalar(
            text("SELECT current_version_id FROM projects WHERE id = :p"), {"p": project_id}
        )
        if checkpoint is None:
            raise conflict(
                "The project has no code to extend yet: import its repository or ZIP first"
                if extend
                else "The project has no validated checkpoint to add a feature to; build it first",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        await budgets.require_room(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            approval_path=True,
        )
        params = _params(body.description, body.document_ids)
        params["constraints"] = [c.strip() for c in body.constraints if c.strip()]
        params["regression"] = {"suites": list(dict.fromkeys(body.regression.suites))}
        if baseline:
            params["regression"]["baseline"] = True
        if extend:
            # Held to the extend rules at its final checkpoint (17 §5.3, extend_rules).
            params["extend"] = True
        params["base_version_id"] = str(checkpoint)
        if body.external_item_ids:
            params["external_items"] = await integrations.items_for_feature(
                db, project_id, body.external_item_ids
            )
        run = await service.create_run(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            kind="feature",
            params=params,
            requested_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        if (run.params or {}).get("external_items"):
            # 17 §6: the items move to "in progress" and get a comment linking the run.
            await integrations.queue_status(
                db, organization_id=run.organization_id, run_id=run.id, event="started"
            )
        return await _out(db, run)


@router.post(
    "/projects/{project_id}/modernize", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED
)
async def start_modernize(
    project_id: UUID,
    body: ModernizeIn,
    db: DbDep,
    principal: PrincipalDep,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    """Start a ``modernize`` run (13 §2.17, 15 Part B). Before planning, the run records what the
    untouched code passes: build, start and every test suite (the baseline). The planner then
    plans the chosen operations, starting with an impact analysis, and the final checkpoint
    holds the changed code to that baseline with ``regression_tests``. The project needs code:
    an imported repository or a completed build. The plan waits for approval by default."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        for path in body.scope_paths or []:
            if not _SCOPE_PATH.fullmatch(path) or path.startswith("/") or ".." in path.split("/"):
                raise field_error(
                    "scope_paths",
                    f"{path!r} is not a path pattern inside the project, such as app/**",
                    "invalid_path",
                )
        checkpoint = await db.scalar(
            text("SELECT current_version_id FROM projects WHERE id = :p"), {"p": project_id}
        )
        if checkpoint is None:
            raise conflict(
                "The project has no code to modernize yet: import a repository or build it first",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        await budgets.require_room(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            approval_path=True,
        )
        operations = list(dict.fromkeys(body.operations))
        params = _params(modernize.request_text(operations, body.notes), body.document_ids)
        params["operations"] = operations
        if body.scope_paths:
            params["scope_paths"] = list(dict.fromkeys(body.scope_paths))
        options = body.options.model_dump(exclude_none=True) if body.options else {}
        if options:
            params["options"] = options
        params["base_version_id"] = str(checkpoint)
        run = await service.create_run(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            kind="modernize",
            params=params,
            requested_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        return await _out(db, run)


@router.post(
    "/projects/{project_id}/tests/run", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED
)
async def start_tests(
    project_id: UUID,
    body: TestRunIn,
    db: DbDep,
    principal: PrincipalDep,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    """Start a ``test`` run (13 §2.20): the chosen suites run as gates on the project's current
    code. No agent works and nothing is changed: no fix, no commit, no checkpoint. The run fails
    when a suite fails or cannot run; its results are under ``/tests`` and ``/gates``."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        unavailable = [s for s in body.suites if s in SUITES_NOT_BUILT]
        if unavailable:
            raise field_error("suites", SUITES_NOT_BUILT[unavailable[0]], "unsupported")
        checkpoint = await db.scalar(
            text("SELECT current_version_id FROM projects WHERE id = :p"), {"p": project_id}
        )
        if checkpoint is None:
            raise conflict(
                "The project has no validated checkpoint to test; build it first",
                ProblemCode.INVALID_STATE_TRANSITION,
            )
        gates = list(dict.fromkeys(SUITE_GATES[s] for s in body.suites))
        run = await service.create_test_run(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            gates=gates,
            params={"suites": list(dict.fromkeys(body.suites)), "ref": body.ref},
            requested_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        return await _out(db, run)


@router.post(
    "/projects/{project_id}/execute", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED
)
async def start_execute(
    project_id: UUID,
    body: ExecuteIn,
    db: DbDep,
    principal: PrincipalDep,
    idempotency_key: IdempotencyKey = None,
) -> RunOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.START_RUN)
        await budgets.require_room(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            approval_path=True,
        )
        params = _params(body.prompt, body.document_ids)
        options = body.options.model_dump(exclude_none=True) if body.options else {}
        release = options.get("release")
        if release is not None and body.plan_run_id is None:
            # The approved scope of this release is what the run builds; a prompt given with
            # it adds to it.
            scoped = await product_scope.release_brief(db, project_id, int(release))
            if scoped is None:
                raise field_error(
                    "options.release",
                    f"Release {release} has no approved features: approve the product scope first",
                    "missing_scope",
                )
            extra = str(params.get("prompt") or "").strip()
            params["prompt"] = f"{scoped}\n\n{extra}".strip()[:20_000]
            params["release"] = int(release)
        if options.get("skip_plan_approval") and await approvals.plan_approval_set(db, project_id):
            raise conflict(
                "Plan approval is required by the project or organization settings",
                ProblemCode.APPROVAL_REQUIRED,
            )
        source: ExecutionRun | None = None
        if body.plan_run_id is not None:
            source = await service.get_run(db, project_id, body.plan_run_id)
        elif not params:  # no prompt or documents: build from the latest plan
            source = await db.scalar(
                select(ExecutionRun)
                .where(
                    ExecutionRun.project_id == project_id,
                    ExecutionRun.kind == "plan",
                    ExecutionRun.status == "completed",
                    ExecutionRun.plan_version > 0,
                )
                .order_by(ExecutionRun.run_no.desc())
                .limit(1)
            )
            if source is None:
                raise field_error(
                    "prompt", "Give a prompt or documents, or plan first", "missing_plan_or_prompt"
                )
        if source is not None and (
            source.kind != "plan" or source.status != "completed" or not source.plan
        ):
            raise conflict(
                "That run has no completed plan to build from", ProblemCode.INVALID_STATE_TRANSITION
            )
        if source is not None:
            params["plan_run_id"] = str(source.id)
        if options:
            params["options"] = options
        if body.budget_usd is not None:
            params["budget_usd"] = str(body.budget_usd)
        run = await service.create_run(
            db,
            organization_id=access.project.organization_id,
            project_id=project_id,
            kind="build",
            params=params,
            requested_by=principal.user_id,
            idempotency_key=idempotency_key,
        )
        if body.budget_usd is not None and run.budget_id is None and run.status == "queued":
            try:
                run.budget_id = await budget_manager.create_run_budget(
                    db,
                    org_id=access.project.organization_id,
                    project_id=project_id,
                    run_id=run.id,
                    limit_usd=body.budget_usd,
                )
            except budget_manager.RunBudgetError as exc:
                raise field_error("budget_usd", str(exc), "exceeds_project_budget") from None
        if source is not None and source.plan and run.plan_version == 0:
            snapshot = source.plan
            graph = {
                "schema_version": 1,
                "tasks": snapshot.get("tasks", []),
                # V8 keeps the final checkpoint's gates and re-covers every leaf task.
                "checkpoints": list(snapshot.get("checkpoints", [])),
            }
            try:
                plan = validate(graph)
            except PlanRejectedError as exc:  # the validator changed since the plan was made
                raise conflict(
                    f"The stored plan no longer validates: {exc}",
                    ProblemCode.INVALID_STATE_TRANSITION,
                ) from exc
            # The build is expected to cost what its plan was (07 §11.4): kept on the build, it
            # is what the build's spend is compared with.
            run.estimate = source.estimate
            await service.insert_plan(db, run, plan)
        return await _out(db, run)
