"""Run and task operations (08 §A1 RunService, §A8, §A10-A11; 13 §2.10-2.11).

Every function runs inside the caller's tenant transaction and emits its events there (03 §10).
State changes go through the state machines in :mod:`aifp.orchestrator.states`; the orchestrator
is woken with ``NOTIFY run_wakeup`` after commit.

Attempt outcomes (the executor's contract, 08 §A8):

- ``completed``: the task needs a ``merged_commit`` unless it owns no paths;
- ``failed`` (counted): the same error fingerprint as the previous failure blocks the task
  (``stagnation``); a non-retryable error or the last attempt fails it; otherwise it retries
  after 10 s (before attempt 2) or 60 s (before attempt 3), plus up to 20% jitter;
- ``infra`` (``provider_transient``, ``sandbox_unavailable``, ``worker_lost``): not counted and
  not charged to the task's total time; retried after 30 s, 60 s, 2 min, 4 min, then every
  5 minutes (+/-25%, :func:`aifp.jobs.queue.infra_retry_delay_s`). Only ``infra_give_up_s``
  (an hour) of infrastructure trouble in a row fails the task with ``infra_exhausted``.
  ``last_error`` keeps since when (``infra_since``), how many attempts it took
  (``infra_retries``) and when the next one starts (``retry_in_s``). Five quick retries used
  to fail a build's first task, and everything behind it, while ten builds shared one laptop;
- ``waiting``: suspended on ``wait_reason``.

A ``failed`` outcome that would retry a task past its total time across attempts (08 §A9,
:mod:`aifp.orchestrator.tasktime`) fails it with ``task_timeout`` instead; the attempt's own
error stays in ``last_error.last_attempt``.

Every outcome releases the task's file leases.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, conflict, field_error, not_found, problem
from aifp.core.ids import uuid7
from aifp.core.settings import get_settings
from aifp.events import service as events
from aifp.jobs import queue
from aifp.orchestrator import tasktime
from aifp.orchestrator.models import ExecutionRun, ExecutionTask, FileLease, TaskDependency
from aifp.orchestrator.plan import ValidatedPlan
from aifp.orchestrator.states import (
    NON_TERMINAL_RUN,
    REOPENABLE,
    SKIPPABLE,
    SUSPENDED_RUN,
    TERMINAL_TASK,
    InvalidTransitionError,
    RunStatus,
    TaskStatus,
    check_run_transition,
    check_task_transition,
)

R, T = RunStatus, TaskStatus
PERSON_TRIGGERS = frozenset({"user", "api"})  # the run quotas apply to these starts
ORCHESTRATE_JOB = "run_orchestrate"
SUSPENDED_AT = "suspended_at"  # run.summary: since when the run has been suspended
TASK_EXECUTE_JOB = "task_execute"
PLAN_JOB = "run_plan"
ANALYZE_JOB = "run_analyze"
# Run kinds whose first step is the planner (04 §10.1).
PLANNING_KINDS = frozenset({"build", "plan", "feature", "modernize", "migrate", "transform"})
WAKEUP_CHANNEL = "run_wakeup"
RETRY_BACKOFF_S = {2: 10.0, 3: 60.0}  # before counted attempt n
INFRA_SINCE = "infra_since"  # last_error: when the task's infrastructure trouble began
INFRA_KEYS = frozenset({INFRA_SINCE, "infra_retries", "retry_in_s"})  # the streak's last_error keys
_rng = random.Random()  # noqa: S311 - jitter, not security

RunKind = Literal[
    "analyze", "plan", "build", "feature", "modernize", "migrate", "test", "fix", "export",
    "transform",
]  # fmt: skip


def _now() -> datetime:
    return datetime.now(UTC)


def _jitter(seconds: float) -> float:
    return seconds * (1 + _rng.random() * 0.2)


async def wake(session: AsyncSession, run_id: UUID) -> None:
    """Delivered on commit; the orchestrator polls every 2 s anyway (08 §A6.3)."""
    await session.execute(text("SELECT pg_notify(:c, :r)"), {"c": WAKEUP_CHANNEL, "r": str(run_id)})


async def emit_run(session: AsyncSession, run: ExecutionRun, type_: str, **data: Any) -> None:
    await events.emit(
        session,
        organization_id=run.organization_id,
        project_id=run.project_id,
        run_id=run.id,
        type=type_,
        data={"run_id": str(run.id), "run_no": run.run_no, **data},
    )


async def emit_task(
    session: AsyncSession, task: ExecutionTask, old: str, new: str, reason: str | None = None
) -> None:
    data: dict[str, Any] = {"task_id": str(task.id), "key": task.task_key, "from": old, "to": new}
    if reason:
        data["reason"] = reason
    await events.emit(
        session,
        organization_id=task.organization_id,
        project_id=task.project_id,
        run_id=task.run_id,
        task_id=task.id,
        type="task.status_changed",
        data=data,
    )


async def set_run_status(
    session: AsyncSession, run: ExecutionRun, new: RunStatus, *, now: datetime | None = None
) -> None:
    old = run.status
    check_run_transition(old, new)
    run.status = new.value
    now = now or _now()
    if new is R.RUNNING and run.started_at is None:
        run.started_at = now
    # The wall clock (08 §A9) limits the time a run works, not the time it waits for a person,
    # a budget or a usage limit: the time spent suspended is given back on the way out.
    if new in SUSPENDED_RUN and old not in {s.value for s in SUSPENDED_RUN}:
        run.summary = {**(run.summary or {}), SUSPENDED_AT: now.isoformat()}
    elif old in {s.value for s in SUSPENDED_RUN} and new not in SUSPENDED_RUN:
        summary = dict(run.summary or {})
        raw = summary.pop(SUSPENDED_AT, None)
        since = datetime.fromisoformat(raw) if isinstance(raw, str) else None
        if since is not None and run.started_at is not None and now > since:
            run.started_at = run.started_at + (now - since)
        run.summary = summary
    if new in {R.COMPLETED, R.FAILED, R.CANCELLED}:
        run.completed_at = now
        run.phase = None
    await emit_run(session, run, "run.status_changed", **{"from": old, "to": new.value})


async def set_task_status(
    session: AsyncSession,
    task: ExecutionTask,
    new: TaskStatus,
    *,
    reason: str | None = None,
    now: datetime | None = None,
) -> None:
    old = task.status
    check_task_transition(old, new)
    now = now or _now()
    task.status = new.value
    if new is not T.WAITING:
        task.wait_reason = None
    if new is not T.RETRYING:
        task.retry_at = None
    if new is T.BLOCKED or new is T.SKIPPED:
        task.blocked_reason = reason
    if new is T.RUNNING and task.started_at is None:
        task.started_at = now
    if new in TERMINAL_TASK:
        task.completed_at = now
    await emit_task(session, task, old, new.value, reason)


async def release_leases(session: AsyncSession, task_ids: Sequence[UUID], now: datetime) -> None:
    if task_ids:
        await session.execute(
            update(FileLease)
            .where(FileLease.task_id.in_(task_ids), FileLease.released_at.is_(None))
            .values(released_at=now)
        )


# --- runs -------------------------------------------------------------------------------------


async def create_run(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    kind: RunKind,
    params: dict[str, Any] | None = None,
    requested_by: UUID | None = None,
    trigger: str = "user",
    idempotency_key: str | None = None,
) -> ExecutionRun:
    """Allocate ``run_no`` under the project row lock; one non-terminal run per project (v1).
    A deleted project, or one of a deleted organization, gets no new run (05 §11 steps 1 and
    4), whoever asks. The organization is read after the project lock, in its own statement, so
    a deletion that held the lock is seen."""
    owner = await session.scalar(
        text(
            "SELECT organization_id FROM projects WHERE id = :p AND deleted_at IS NULL FOR UPDATE"
        ),
        {"p": project_id},
    )
    if owner is None or not await session.scalar(
        text("SELECT 1 FROM organizations WHERE id = :o AND deleted_at IS NULL"),
        {"o": owner},
    ):
        raise not_found()
    if idempotency_key is not None:
        existing = await session.scalar(
            select(ExecutionRun).where(
                ExecutionRun.project_id == project_id,
                ExecutionRun.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return existing
    active = await session.scalar(
        select(ExecutionRun.run_no).where(
            ExecutionRun.project_id == project_id,
            ExecutionRun.status.in_([s.value for s in NON_TERMINAL_RUN]),
        )
    )
    if active is not None:
        raise conflict(f"Run {active} is still active", ProblemCode.RUN_ALREADY_ACTIVE)
    if trigger in PERSON_TRIGGERS:
        await _within_quotas(session, organization_id, project_id)
    last = await session.scalar(
        select(func.coalesce(func.max(ExecutionRun.run_no), 0)).where(
            ExecutionRun.project_id == project_id
        )
    )
    run_no = int(last or 0) + 1
    run = ExecutionRun(
        id=uuid7(),
        organization_id=organization_id,
        project_id=project_id,
        run_no=run_no,
        kind=kind,
        status=R.QUEUED.value,
        phase="planning",
        trigger=trigger,
        requested_by=requested_by,
        params=params or {},
        plan_version=0,
        git_branch=f"aif/run/{run_no}",
        idempotency_key=idempotency_key,
        summary={},
    )
    session.add(run)
    await session.flush()
    await emit_run(session, run, "run.created", kind=kind, status=run.status)
    await queue.enqueue(
        session,
        job_type=ORCHESTRATE_JOB,
        payload={"run_id": str(run.id)},
        organization_id=organization_id,
        queue="orchestrator",
        dedupe_key=str(run.id),
        priority=60,
    )
    return run


async def _within_quotas(session: AsyncSession, organization_id: UUID, project_id: UUID) -> None:
    """SC-21's run quotas (09 §7.6, FR-SEC-12, P8 slice 2), for runs a person starts in the UI or
    through the API (:data:`PERSON_TRIGGERS`; a run the platform starts itself, such as a
    readiness fix or a resume, is never refused): at most
    ``org_max_concurrent_runs`` active runs in the organisation and
    ``project_run_starts_per_hour`` starts per project in the last hour. Over a quota the start
    is refused with ``429 quota_exceeded``, the reason and when to try again. Checked under a
    per-organisation transaction lock, so two projects starting at once cannot both slip past."""
    settings = get_settings()
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"aifp:runs:{organization_id}"},
    )
    active = int(
        await session.scalar(
            select(func.count()).where(
                ExecutionRun.organization_id == organization_id,
                ExecutionRun.status.in_([s.value for s in NON_TERMINAL_RUN]),
            )
        )
        or 0
    )
    limit = settings.org_max_concurrent_runs
    if active >= limit:
        raise problem(
            ProblemCode.QUOTA_EXCEEDED, 429,
            f"The organization already has {active} active runs (the limit is {limit}); "
            "start this one when one of them ends",
            context={"quota": "concurrent_runs", "active": active, "limit": limit},
            headers={"Retry-After": "60"},
        )  # fmt: skip
    hour = await session.execute(
        text(
            "SELECT count(*) AS started, min(created_at) AS first FROM execution_runs "
            "WHERE project_id = :p AND created_at > now() - interval '1 hour'"
        ),
        {"p": project_id},
    )
    started, first = hour.one()
    per_hour = settings.project_run_starts_per_hour
    if int(started or 0) >= per_hour:
        wait = await session.scalar(
            text(
                "SELECT greatest(1, ceil(extract(epoch FROM "
                "(CAST(:first AS timestamptz) + interval '1 hour' - now()))))"
            ),
            {"first": first},
        )
        raise problem(
            ProblemCode.QUOTA_EXCEEDED, 429,
            f"This project started {started} runs in the last hour (the limit is {per_hour})",
            context={"quota": "run_starts_per_hour", "started": int(started), "limit": per_hour},
            headers={"Retry-After": str(int(wait or 60))},
        )  # fmt: skip


async def create_test_run(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    gates: list[str],
    params: dict[str, Any],
    requested_by: UUID | None = None,
    idempotency_key: str | None = None,
) -> ExecutionRun:
    """A ``test`` run (13 §2.20): no planner and no tasks. Its plan is one ``final`` checkpoint
    with the test gates, so the tick goes straight to the gate job, which only observes
    (:mod:`aifp.orchestrator.checkpoints`)."""
    run = await create_run(
        session,
        organization_id=organization_id,
        project_id=project_id,
        kind="test",
        params=params,
        requested_by=requested_by,
        idempotency_key=idempotency_key,
    )
    if run.plan_version == 0 and run.status == R.QUEUED.value:  # not an idempotent replay
        run.plan = {
            "schema_version": 1,
            "tasks": [],
            "checkpoints": [{"name": "final", "after": [], "gates": gates}],
        }
        run.plan_version = 1
        run.phase = "testing"
        await session.flush()
    return run


async def insert_plan(
    session: AsyncSession, run: ExecutionRun, plan: ValidatedPlan
) -> list[ExecutionTask]:
    """Insert a validated graph, its edges and the plan snapshot in one transaction (08 §A5)."""
    if run.status not in {R.QUEUED.value, R.RUNNING.value} or run.plan_version != 0:
        raise conflict("This run already has a plan", ProblemCode.INVALID_STATE_TRANSITION)
    by_key: dict[str, ExecutionTask] = {}
    for seq, planned in enumerate(plan.tasks):
        task = ExecutionTask(
            id=uuid7(),
            organization_id=run.organization_id,
            project_id=run.project_id,
            run_id=run.id,
            task_key=planned.key,
            role=planned.role,
            task_type=planned.task_type,
            inserted_cause="plan",
            title=planned.title,
            spec={
                "goal": planned.spec,
                "seq": seq,
                **({"kit": planned.kit} if planned.kit else {}),
                **({"sprint": planned.sprint} if planned.sprint is not None else {}),
                **({"document": planned.document} if planned.document else {}),
                # Why a review was planned (V9): the reviewed task's risk classes.
                **({"risk": list(planned.risk)} if planned.risk else {}),
            },
            requirement_keys=list(planned.requirements),
            owned_paths=list(planned.owned_paths),
            read_paths=list(planned.read_paths),
            gates=list(planned.gates),
            condition=planned.condition,
            priority=planned.priority,
            critical_path=plan.critical_path[planned.key],
            estimate=planned.estimate.model_dump(exclude_none=True) if planned.estimate else None,
            status=T.PENDING.value,
        )
        session.add(task)
        by_key[planned.key] = task
    await session.flush()
    for edge in plan.edges:
        session.add(
            TaskDependency(
                organization_id=run.organization_id,
                project_id=run.project_id,
                run_id=run.id,
                task_id=by_key[edge.task].id,
                depends_on_task_id=by_key[edge.depends_on].id,
                kind=edge.kind,
            )
        )
    run.plan = plan.snapshot()
    run.plan_version = 1
    await session.flush()
    for task in by_key.values():
        await events.emit(
            session,
            organization_id=run.organization_id,
            project_id=run.project_id,
            run_id=run.id,
            task_id=task.id,
            type="task.created",
            data={
                "task_id": str(task.id),
                "key": task.task_key,
                "role": task.role,
                "cause": "plan",
            },
        )
    await emit_run(
        session, run, "run.plan_ready", plan_version=1, tasks=len(by_key), estimate=run.estimate
    )
    await wake(session, run.id)
    return list(by_key.values())


async def get_run(
    session: AsyncSession, project_id: UUID, run_id: UUID, *, lock: bool = False
) -> ExecutionRun:
    query = select(ExecutionRun).where(
        ExecutionRun.id == run_id, ExecutionRun.project_id == project_id
    )
    run = await session.scalar(query.with_for_update() if lock else query)
    if run is None:
        raise not_found()
    return run


async def request_cancel(
    session: AsyncSession, run: ExecutionRun, reason: str | None = None
) -> ExecutionRun:
    if run.status not in {s.value for s in NON_TERMINAL_RUN}:
        raise conflict(
            f"A {run.status} run cannot be cancelled", ProblemCode.INVALID_STATE_TRANSITION
        )
    if run.cancel_requested_at is None:
        run.cancel_requested_at = _now()
        run.cancel_reason = (reason or "user")[:500]
        await emit_run(session, run, "run.cancel_requested", reason=run.cancel_reason)
        await ensure_orchestrator(session, run)
    return run


async def request_pause(
    session: AsyncSession, run: ExecutionRun, *, now_mode: bool = False
) -> ExecutionRun:
    if run.status != R.RUNNING.value or run.cancel_requested_at is not None:
        raise conflict(f"A {run.status} run cannot be paused", ProblemCode.INVALID_STATE_TRANSITION)
    if run.pause_requested_at is None:
        run.pause_requested_at = _now()
        run.pause_mode = "now" if now_mode else "soft"
        run.paused_reason = "user"
        await emit_run(session, run, "run.pause_requested", mode=run.pause_mode)
        await wake(session, run.id)
    return run


async def resume(
    session: AsyncSession, run: ExecutionRun, *, now: datetime | None = None
) -> ExecutionRun:
    """``paused`` / ``budget_exhausted`` → ``running`` (08 §A11). The time it was suspended does
    not count towards the wall clock. A failed run carries on with :func:`continue_run`."""
    if run.status not in {R.PAUSED.value, R.BUDGET_EXHAUSTED.value}:
        raise conflict(
            f"A {run.status} run cannot be resumed", ProblemCode.INVALID_STATE_TRANSITION
        )
    run.pause_requested_at = None
    run.pause_mode = None
    run.paused_reason = None
    if "paused_limit" in (run.summary or {}):  # which run limit paused it (orchestrator.guards)
        run.summary = {k: v for k, v in run.summary.items() if k != "paused_limit"}
    await set_run_status(session, run, R.RUNNING, now=now)
    await ensure_orchestrator(session, run)
    return run


CONTINUABLE_RUN = frozenset({R.FAILED.value, R.CANCELLED.value})
CONTINUED_TASKS = frozenset({T.CANCELLED.value, T.FAILED.value, T.BLOCKED.value})
MAX_ATTEMPTS_CAP = 10


async def continue_run(
    session: AsyncSession, run: ExecutionRun, *, now: datetime | None = None
) -> ExecutionRun:
    """Carry on a ``failed`` or ``cancelled`` run that has a plan, instead of starting over.

    A new run branches from ``main`` and plans again, so everything an unfinished run built is
    left behind on its run branch. Continuing keeps the run: its plan, its run branch with every
    merged task, and its completed tasks. Tasks that were cancelled, failed or blocked go back to
    ``pending`` with at least one attempt and 45 minutes left; the next tick makes the ones whose
    dependencies are done ``ready``. The run's wall clock starts again from now.

    Refused while another run of the project is active (one non-terminal run per project), and
    for a run without a plan (nothing to continue: start a new run).
    """
    if run.status not in CONTINUABLE_RUN:
        raise conflict(
            f"A {run.status} run cannot be continued", ProblemCode.INVALID_STATE_TRANSITION
        )
    if run.plan_version == 0 or run.kind == "test":
        raise conflict(
            "This run has no plan to continue; start a new run",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    await session.execute(
        text("SELECT id FROM projects WHERE id = :p FOR UPDATE"), {"p": run.project_id}
    )
    active = await session.scalar(
        select(ExecutionRun.run_no).where(
            ExecutionRun.project_id == run.project_id,
            ExecutionRun.status.in_([s.value for s in NON_TERMINAL_RUN]),
        )
    )
    if active is not None:
        raise conflict(
            f"Run {active} is still active; stop it before continuing run {run.run_no}",
            ProblemCode.RUN_ALREADY_ACTIVE,
        )
    tasks = list(
        await session.scalars(
            select(ExecutionTask).where(ExecutionTask.run_id == run.id).with_for_update()
        )
    )
    reopened = 0
    for task in tasks:
        # A checkpoint's debugging task stays as it ended: the checkpoint starts a new one.
        if task.status not in CONTINUED_TASKS or task.inserted_cause == "debug":
            continue
        if task.attempt_count >= task.max_attempts:
            task.max_attempts = min(task.attempt_count + 1, MAX_ATTEMPTS_CAP)
        await tasktime.grant(session, task, tasktime.ATTEMPT_WALL_CLOCK_S)
        old = task.status
        task.status = T.PENDING.value
        task.blocked_reason = None
        task.wait_reason = None
        task.retry_at = None
        task.completed_at = None
        task.error_fingerprint = None
        task.current_agent_execution_id = None
        await emit_task(session, task, old, T.PENDING.value, "run_continued")
        reopened += 1
    await session.execute(
        text(
            "UPDATE budgets SET max_retry_budget_pct = 100 WHERE scope_type = 'task' "
            "AND scope_id IN (SELECT id FROM execution_tasks WHERE run_id = :run)"
        ),
        {"run": run.id},
    )
    old_status = run.status
    now = now or _now()
    run.status = R.RUNNING.value  # not a normal transition: only this reopens a finished run
    run.started_at = now  # the wall clock (08 §A9) counts from the continuation
    run.completed_at = None
    run.cancel_requested_at = None
    run.cancel_reason = None
    run.failure_reason = None
    run.error = None
    run.pause_requested_at = None
    run.pause_mode = None
    run.paused_reason = None
    run.phase = "developing"
    # A checkpoint that failed gets fresh debugging cycles: continuing is a person's decision to
    # try again, and a failed state would fail the run again at once.
    summary = {k: v for k, v in (run.summary or {}).items() if k != "paused_limit"}
    states = summary.get("checkpoints")
    if isinstance(states, dict):
        # The cycle count goes on (each cycle's debugging task has its own key); the limit
        # counts from here.
        summary["checkpoints"] = {
            name: (
                {
                    "status": "pending",
                    "cycle": int(state.get("cycle", 0)),
                    "cycle_base": int(state.get("cycle", 0)),
                }
                # A run stopped (cancelled, timed out) in the middle of a cycle left its checkpoint
                # debugging or running with a task or gate job that is gone: it starts over too.
                if isinstance(state, dict)
                and state.get("status") in {"failed", "debugging", "running"}
                else state
            )
            for name, state in states.items()
        }
    run.summary = {**summary, "continued": int(summary.get("continued", 0)) + 1}
    await emit_run(
        session,
        run,
        "run.status_changed",
        **{"from": old_status, "to": run.status, "reason": "continued", "reopened": reopened},
    )
    await session.flush()
    await ensure_orchestrator(session, run)
    return run


async def pause_project(session: AsyncSession, project_id: UUID) -> None:
    """08 §A4: a suspended run (waiting for approval, budget, a person) shows the project paused."""
    await session.execute(
        text(
            "UPDATE projects SET paused_from_status = status, status = 'paused' "
            "WHERE id = :p AND status <> 'paused'"
        ),
        {"p": project_id},
    )


async def ensure_orchestrator(session: AsyncSession, run: ExecutionRun) -> None:
    """A suspended run has no orchestrator job; one is (re)enqueued, deduplicated per run."""
    await queue.enqueue(
        session,
        job_type=ORCHESTRATE_JOB,
        payload={"run_id": str(run.id)},
        organization_id=run.organization_id,
        queue="orchestrator",
        dedupe_key=str(run.id),
        priority=60,
    )
    await wake(session, run.id)


# --- tasks ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AttemptOutcome:
    """``blocked`` ends the task with ``error_class`` as the reason (a used-up task or retry
    budget, 07 §7.5); ``requeued`` returns it to ``ready``. ``counted=False`` gives the attempt
    back (a budget refusal is not the task's fault, 07 §7.6)."""

    kind: Literal["completed", "failed", "infra", "waiting", "blocked", "requeued"]
    merged_commit: str | None = None
    result: dict[str, Any] | None = None
    error_class: str | None = None
    error: dict[str, Any] | None = None
    fingerprint: str | None = None
    retryable: bool = True
    wait_reason: (
        Literal["human_input", "approval", "change_request", "provider_unavailable"] | None
    ) = None
    counted: bool = True


async def get_task(
    session: AsyncSession, project_id: UUID, task_id: UUID, *, lock: bool = False
) -> ExecutionTask:
    query = select(ExecutionTask).where(
        ExecutionTask.id == task_id, ExecutionTask.project_id == project_id
    )
    task = await session.scalar(query.with_for_update() if lock else query)
    if task is None:
        raise not_found()
    return task


async def record_outcome(
    session: AsyncSession,
    task: ExecutionTask,
    outcome: AttemptOutcome,
    *,
    now: datetime | None = None,
) -> ExecutionTask:
    """Apply one attempt's outcome to a running task (the TaskExecutor's contract, 08 §A8)."""
    now = now or _now()
    if task.status != T.RUNNING.value:
        raise InvalidTransitionError("task", task.status, f"outcome:{outcome.kind}")
    previous = task.last_error or {}
    if outcome.error is not None:
        task.last_error = {**outcome.error, "error_class": outcome.error_class}
    if not outcome.counted:
        task.attempt_count = max(0, task.attempt_count - 1)
    if outcome.kind == "completed":
        task.merged_commit = outcome.merged_commit or task.merged_commit
        if task.owned_paths and task.merged_commit is None:
            msg = "a task that owns paths completes only with its merge commit (08 §A14)"
            raise ValueError(msg)
        task.result = outcome.result
        await set_task_status(session, task, T.COMPLETED, now=now)
    elif outcome.kind == "waiting":
        await set_task_status(session, task, T.WAITING, now=now)
        task.wait_reason = outcome.wait_reason or "human_input"
    elif outcome.kind == "blocked":
        await set_task_status(session, task, T.BLOCKED, reason=outcome.error_class, now=now)
    elif outcome.kind == "requeued":
        await set_task_status(session, task, T.READY, reason=outcome.error_class, now=now)
    elif outcome.kind == "infra":
        await _infra_retry(session, task, previous, now)
    else:
        stagnated = (
            outcome.fingerprint is not None and outcome.fingerprint == task.error_fingerprint
        )
        task.error_fingerprint = outcome.fingerprint
        if stagnated:
            await set_task_status(session, task, T.BLOCKED, reason="stagnation", now=now)
        elif not outcome.retryable or task.attempt_count >= task.max_attempts:
            await set_task_status(session, task, T.FAILED, reason=outcome.error_class, now=now)
        elif await tasktime.left_s(session, task, now=now) <= 0:
            await _time_out(session, task, now)
        else:
            await set_task_status(session, task, T.RETRYING, now=now)
            delay = RETRY_BACKOFF_S.get(task.attempt_count + 1, 60.0)
            task.retry_at = now + timedelta(seconds=_jitter(delay))
    if outcome.kind != "infra" and task.last_error and INFRA_SINCE in task.last_error:
        # Any other outcome ends the streak of infrastructure trouble.
        task.last_error = {k: v for k, v in task.last_error.items() if k not in INFRA_KEYS}
    await release_leases(session, [task.id], now)
    await session.flush()
    await wake(session, task.run_id)
    return task


def infra_streak(last_error: dict[str, Any] | None, now: datetime) -> tuple[datetime, int]:
    """Since when the task's infrastructure trouble has lasted and how many attempts it ended:
    carried on from the previous outcome when that was infrastructure trouble too, else from
    ``now``."""
    previous = last_error or {}
    raw = previous.get(INFRA_SINCE)
    if isinstance(raw, str):
        try:
            since = datetime.fromisoformat(raw)
        except ValueError:
            return now, 0
        return since, int(previous.get("infra_retries") or 0)
    return now, 0


async def _infra_retry(
    session: AsyncSession, task: ExecutionTask, previous: dict[str, Any], now: datetime
) -> None:
    """An infrastructure outcome: the attempt is given back (not counted, and its time is not
    charged to the task's total, :mod:`aifp.orchestrator.tasktime`), and the task retries after
    a growing wait, until ``infra_give_up_s`` of such outcomes in a row fail it."""
    task.attempt_count = max(0, task.attempt_count - 1)
    task.infra_retry_count += 1  # a new job key (and worktree) for the next attempt
    since, retries = infra_streak(previous, now)
    lasted = (now - since).total_seconds()
    error = dict(task.last_error or {})
    error.update({INFRA_SINCE: since.isoformat(), "infra_retries": retries + 1})
    give_up = get_settings().infra_give_up_s
    if lasted >= give_up:
        error.update(
            error_class="infra_exhausted",
            message=(
                f"infrastructure trouble for {round(lasted / 60)} minutes in a row "
                f"({retries + 1} attempts); the last: {error.get('message') or 'no detail'}"
            )[:1000],
        )
        task.last_error = error
        await set_task_status(session, task, T.FAILED, reason="infra_exhausted", now=now)
        return
    delay = queue.infra_retry_delay_s(retries, _rng)
    error["retry_in_s"] = round(delay)
    task.last_error = error
    await set_task_status(session, task, T.RETRYING, reason=error.get("error_class"), now=now)
    task.retry_at = now + timedelta(seconds=delay)


async def _time_out(session: AsyncSession, task: ExecutionTask, now: datetime) -> None:
    """The task's total time across attempts is used up (08 §A9): it fails instead of retrying."""
    last_attempt = task.last_error
    task.last_error = {"message": tasktime.describe(task), "error_class": tasktime.TASK_TIMEOUT}
    if last_attempt:
        task.last_error["last_attempt"] = last_attempt
    await set_task_status(session, task, T.FAILED, reason=tasktime.TASK_TIMEOUT, now=now)


async def answer_wait(session: AsyncSession, task: ExecutionTask) -> ExecutionTask:
    """A question was answered, an approval granted or a change merged: ``waiting → ready``."""
    await set_task_status(session, task, T.READY)
    await session.flush()
    await wake(session, task.run_id)
    return task


async def retry_task(
    session: AsyncSession,
    task: ExecutionTask,
    *,
    tier_hint: str | None = None,
    note: str | None = None,
) -> ExecutionTask:
    """Manual retry (13 §2.11): reopen a failed/blocked task with one extra attempt, and time for
    at least one attempt (45 minutes) beyond what it used when its total is short (08 §A9).

    The 07 §7.5 retry share (30% of the task's tokens) bounds automatic retries; a person who
    retries chose to spend more, so the task's retries may then use its whole limit. The task's
    limit and the project budget still bound it, so a task out of tokens stays blocked.

    Dependents blocked because of it (transitively) go back to ``pending`` so the next tick
    re-evaluates them. The run must not be terminal.
    """
    run = await session.scalar(
        select(ExecutionRun).where(ExecutionRun.id == task.run_id).with_for_update()
    )
    assert run is not None
    if run.status not in {s.value for s in NON_TERMINAL_RUN}:
        raise conflict(f"The run is {run.status}", ProblemCode.INVALID_STATE_TRANSITION)
    if TaskStatus(task.status) not in REOPENABLE:
        raise conflict(
            f"Only failed or blocked tasks can be retried (this one is {task.status})",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    if task.status == T.BLOCKED.value and (task.blocked_reason or "").startswith("dependency_"):
        return await _retry_upstream(session, task, tier_hint=tier_hint, note=note)
    if task.attempt_count >= task.max_attempts:
        if task.max_attempts >= 10:
            raise conflict("This task has no attempts left", ProblemCode.INVALID_STATE_TRANSITION)
        task.max_attempts = task.attempt_count + 1
    await tasktime.grant(session, task, tasktime.ATTEMPT_WALL_CLOCK_S)
    await session.execute(
        text(
            "UPDATE budgets SET max_retry_budget_pct = 100 "
            "WHERE scope_type = 'task' AND scope_id = :task"
        ),
        {"task": task.id},
    )
    old = task.status
    task.status = T.READY.value
    task.blocked_reason = None
    task.completed_at = None
    task.error_fingerprint = None
    if task.last_error and INFRA_SINCE in task.last_error:
        # A person's retry starts a new streak: an hour of earlier trouble must not end it.
        task.last_error = {k: v for k, v in task.last_error.items() if k not in INFRA_KEYS}
    if tier_hint is not None:
        task.tier_hint = tier_hint
    if note:
        task.spec = {**task.spec, "retry_note": note[:2000]}
    await emit_task(session, task, old, T.READY.value, "manual_retry")
    await _unblock_dependents(session, task)
    await session.flush()
    await wake(session, task.run_id)
    return task


async def _retry_upstream(
    session: AsyncSession, task: ExecutionTask, *, tier_hint: str | None, note: str | None
) -> ExecutionTask:
    """Retry of a task that only waits on a failed dependency: retry that dependency instead.

    The task itself never ran, so reopening it as ``ready`` would start it before the work it
    depends on. The task named in its ``blocked_reason`` is retried (following the chain to the
    task that failed for its own reasons), which sends this one back to ``pending``. When that
    task is no longer failed or blocked, this one only goes back to ``pending`` for the next tick.
    """
    key = (task.blocked_reason or "").partition(":")[2]
    upstream = await session.scalar(
        select(ExecutionTask).where(
            ExecutionTask.run_id == task.run_id, ExecutionTask.task_key == key
        )
    )
    if upstream is not None and TaskStatus(upstream.status) in REOPENABLE:
        await retry_task(session, upstream, tier_hint=tier_hint, note=note)
    if task.status == T.BLOCKED.value:  # the upstream moved on without this task
        old = task.status
        task.status = T.PENDING.value
        task.blocked_reason = None
        task.completed_at = None
        await emit_task(session, task, old, T.PENDING.value, "upstream_retried")
        await _unblock_dependents(session, task)
        await session.flush()
        await wake(session, task.run_id)
    return task


async def skip_task(
    session: AsyncSession, task: ExecutionTask, *, reason: str | None, force: bool
) -> ExecutionTask:
    """A maintainer's skip (13 §2.11): end a task that is not running as ``skipped``.

    A mandatory task needs ``force`` and a reason. Skipped tasks satisfy hard edges (08 §A13), so
    dependents blocked by it go back to ``pending`` and proceed. Its open questions and pending
    task approvals are cancelled. The run row is locked first, like the tick; the run must not be
    terminal. The skip is kept in ``result.skipped``.
    """
    run = await session.scalar(
        select(ExecutionRun).where(ExecutionRun.id == task.run_id).with_for_update()
    )
    assert run is not None
    task = (
        await session.scalar(
            select(ExecutionTask).where(ExecutionTask.id == task.id).with_for_update()
        )
        or task
    )
    if run.status not in {s.value for s in NON_TERMINAL_RUN}:
        raise conflict(f"The run is {run.status}", ProblemCode.INVALID_STATE_TRANSITION)
    if TaskStatus(task.status) not in SKIPPABLE:
        detail = (
            "A running task is skipped once its attempt ends; pause the run now to end it sooner"
            if task.status == T.RUNNING.value
            else f"A {task.status} task cannot be skipped"
        )
        raise conflict(detail, ProblemCode.INVALID_STATE_TRANSITION)
    if task.is_mandatory and not (force and reason):
        raise field_error(
            "force",
            "This task is mandatory: send force=true and a reason to skip it",
            "force_required",
        )
    now = _now()
    old = task.status
    task.status = T.SKIPPED.value
    task.blocked_reason = "manual_skip"
    task.wait_reason = None
    task.retry_at = None
    task.completed_at = now
    task.result = {
        **(task.result or {}),
        "skipped": {"reason": (reason or "")[:2000], "forced": bool(force), "from": old},
    }
    await session.execute(
        text(
            "UPDATE human_questions SET status = 'cancelled' WHERE task_id = :t AND status = 'open'"
        ),
        {"t": task.id},
    )
    await session.execute(
        text(
            "UPDATE approvals SET status = 'cancelled', decided_at = now() WHERE task_id = :t "
            "AND status = 'pending'"
        ),
        {"t": task.id},
    )
    await release_leases(session, [task.id], now)
    await emit_task(session, task, old, T.SKIPPED.value, "manual_skip")
    await _unblock_dependents(session, task)
    await session.flush()
    await wake(session, task.run_id)
    return task


async def _unblock_dependents(session: AsyncSession, task: ExecutionTask) -> None:
    edges = list(
        await session.execute(
            select(TaskDependency.task_id, TaskDependency.depends_on_task_id).where(
                TaskDependency.run_id == task.run_id, TaskDependency.kind == "hard"
            )
        )
    )
    tasks = {
        t.id: t
        for t in await session.scalars(
            select(ExecutionTask)
            .where(ExecutionTask.run_id == task.run_id)
            .order_by(ExecutionTask.created_at, ExecutionTask.id)  # the tick's lock order
            .with_for_update()
        )
    }
    frontier, seen = [task.id], {task.id}
    while frontier:
        current = tasks[frontier.pop()]
        for dependent_id, upstream in edges:
            dependent = tasks[dependent_id]
            if upstream != current.id or dependent_id in seen:
                continue
            reason = dependent.blocked_reason or ""
            if dependent.status == T.BLOCKED.value and reason.endswith(f":{current.task_key}"):
                seen.add(dependent_id)
                frontier.append(dependent_id)
                old = dependent.status
                dependent.status = T.PENDING.value
                dependent.blocked_reason = None
                dependent.completed_at = None
                await emit_task(session, dependent, old, T.PENDING.value, "upstream_retried")
