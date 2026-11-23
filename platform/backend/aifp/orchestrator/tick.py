"""The orchestrator tick (08 §A6.3): one short transaction per call, idempotent, resumable.

1. Lock the run row. Terminal runs are done; suspended runs wait for a resume (or a cancel).
2. ``queued → running`` on the first tick.
3. Cancellation (08 §A10): pending/ready/retrying/waiting tasks are cancelled at once; running
   attempts get a 30 s grace to acknowledge, then are force-cancelled and their leases released.
   The run ends ``cancelled``, or ``failed``/``wall_clock_exceeded`` when the wall clock caused it
   (:func:`over_wall_clock`).
4. Pause (08 §A11): no dispatch. ``soft`` waits for running attempts; ``now`` returns running
   tasks to ``ready`` (the attempt is not counted). The run becomes ``paused`` when nothing runs.
5. Otherwise build a :class:`~aifp.orchestrator.scheduler.Snapshot` under the project's lease lock
   (``pg_advisory_xact_lock``), apply :func:`~aifp.orchestrator.scheduler.decide`, take file leases
   and enqueue one ``task_execute`` job per dispatched attempt (dedupe ``task_id:attempt_no``).
   The free slots include the run's fair share of the organization's running tasks when other
   runs want them too (P8, :func:`_fair_share`, under the organization's dispatch lock).
6. Checkpoints (:mod:`aifp.orchestrator.checkpoints`): enqueue due checkpoint gates and settle
   debugging cycles. Finish the run when every task is terminal: ``completed`` when all mandatory
   tasks completed or were skipped and, if the plan gates its final checkpoint, that checkpoint
   passed (08 §B6); ``failed`` with ``mandatory_gate_failed`` when a checkpoint failed.
   Failing tasks first get a triage round (:mod:`aifp.orchestrator.replan`, 04 §10.1) that may
   re-plan; a run that is still stuck after it fails with ``all_blocked``.
7. Derive the run phase and the project status from the running task types (08 §A4).

Budgets (07 §7.6, :mod:`aifp.orchestrator.budgets`): before the planner job is queued and before
any task is dispatched, a used-up organization, project or run budget suspends the run instead:
``waiting_approval`` on a ``budget_overrun`` approval, or ``budget_exhausted``. A run that has made
its model calls (07 §7.7, :mod:`aifp.orchestrator.guards`) is ``paused`` with ``call_limit``. The
ready tasks of a role that used its tokens for the run (07 §7.2) are held back, and while one is
ready nothing starts and the run is ``paused`` with ``role_token_limit``.

**Dispatch hold** (P8 resilience): while the sandboxes cannot take more work (the runner does
not answer, or creates wait for its capacity: :mod:`aifp.sandbox.health`), the orchestrator
passes the reason as ``hold`` and nothing new starts; ready tasks stay ready and the run shows
the reason and since when in ``summary.dispatch_hold`` (events ``run.dispatch_held`` and
``run.dispatch_resumed``). The run is not suspended: it starts again by itself.

A run without a plan stays ``running`` in phase ``planning``; the tick enqueues the planner job
(``run_plan``, deduplicated) for planning kinds. A ``plan`` run completes once its plan is stored.

Jobs whose deliveries ran out (``dead``) are settled here too (:mod:`aifp.orchestrator.recovery`,
08 §A14): a dead ``task_execute`` retries or fails its task, a dead ``run_plan`` fails the run
with ``planning_failed``, and a dead ``gate_run`` fails its checkpoint.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.integrations import service as integrations
from aifp.jobs import queue
from aifp.migration import change_report
from aifp.migration import progress as migration_progress
from aifp.orchestrator import (
    approvals,
    budgets,
    checkpoints,
    followups,
    guards,
    questions,
    readiness,
    recovery,
    replan,
)
from aifp.orchestrator.models import ExecutionRun, ExecutionTask, FileLease, TaskDependency
from aifp.orchestrator.scheduler import (
    ConditionContext,
    DepEdge,
    EdgeKind,
    Snapshot,
    TaskNode,
    decide,
    fair_shares,
)
from aifp.orchestrator.service import (
    ANALYZE_JOB,
    PLAN_JOB,
    PLANNING_KINDS,
    TASK_EXECUTE_JOB,
    emit_run,
    release_leases,
    set_run_status,
    set_task_status,
)
from aifp.orchestrator.states import (
    SUSPENDED_RUN,
    TERMINAL_RUN,
    TERMINAL_TASK,
    RunStatus,
    TaskStatus,
)

R, T = RunStatus, TaskStatus
CANCEL_GRACE = timedelta(seconds=30)
LEASE_TTL = timedelta(seconds=60)
WALL_CLOCK_REASON = "wall_clock_exceeded"
# Once every planned task is over, the checkpoints' gates and debugging cycles may run this many
# times the wall clock in all (see over_wall_clock).
CHECKPOINT_WALL_CLOCK_FACTOR = 2
DISPATCH_HOLD = "dispatch_hold"  # run.summary: why nothing new starts now, and since when
# run.summary: when the run last ticked (written at most every TICK_MARK). A tick that finds the
# last one more than OUTAGE ago knows nothing could work on the run meanwhile (the host asleep,
# every worker down): that time does not count against the wall clock (P10 slice 20).
TICKED_AT = "ticked_at"
TICK_MARK = timedelta(seconds=60)
OUTAGE = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class Limits:
    """08 §A6.2 defaults; admin-configurable later."""

    running_per_project: int = 4
    running_per_org: int = 8
    # Task attempts the sandbox host can still take, across every organization (P8: its
    # capacity less the sandboxes kept for checkpoint gates and previews); None: no host limit.
    free_on_host: int | None = None


@dataclass(frozen=True, slots=True)
class TickResult:
    status: str
    active: bool  # the orchestrator should keep ticking this run
    dispatched: tuple[UUID, ...] = ()
    changed: int = 0


# Phases in their forward order (08 §A4); ``debugging`` overrides while a debug task runs.
PHASE_ORDER = (
    "analyzing",
    "planning",
    "architecture_ready",
    "developing",
    "integrating",
    "testing",
    "reviewing",
)
PHASE_OF_TYPE = {
    "extract_requirements": "analyzing",
    "research_stack": "analyzing",
    "analyze_repository": "analyzing",
    "extract_app_model": "analyzing",
    "impact_analysis": "analyzing",
    "design_architecture": "planning",
    "design_database": "planning",
    "design_ui": "planning",
    "scaffold": "developing",
    "implement_backend": "developing",
    "implement_frontend": "developing",
    "implement_db_migration": "developing",
    "migrate_module": "developing",
    "generate_devops": "developing",
    "generate_docs": "developing",
    "integrate": "integrating",
    "generate_tests": "testing",
    "review_code": "reviewing",
    "security_review": "reviewing",
}


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def _tasks(session: AsyncSession, run_id: UUID) -> list[ExecutionTask]:
    rows = await session.scalars(
        select(ExecutionTask)
        .where(ExecutionTask.run_id == run_id)
        .order_by(ExecutionTask.created_at, ExecutionTask.id)
        .with_for_update()
    )
    return list(rows)


async def _finish(
    session: AsyncSession,
    run: ExecutionRun,
    status: RunStatus,
    now: datetime,
    failure_reason: str | None = None,
) -> None:
    if failure_reason is not None:
        run.failure_reason = failure_reason
    await set_run_status(session, run, status, now=now)
    await _project_status(session, run)
    # Nobody needs to answer or approve anything for a finished run.
    await questions.close_for_run(session, run.id)
    await approvals.close_for_run(session, run.id)
    if (
        run.kind in change_report.RUN_KINDS
        and status in {R.COMPLETED, R.FAILED}
        and run.plan_version > 0
    ):
        # 15 §20: what a modernize or feature run changed, written once by a worker job.
        await queue.enqueue(
            session,
            job_type=change_report.REPORT_JOB,
            payload={"run_id": str(run.id)},
            organization_id=run.organization_id,
            dedupe_key=f"change-report:{run.id}",
        )
    if (run.params or {}).get("external_items") and status in {R.COMPLETED, R.FAILED}:
        # 17 §6: the run's pulled items move to "in review" (or just get a comment on failure).
        await integrations.queue_status(
            session,
            organization_id=run.organization_id,
            run_id=run.id,
            event="completed" if status == R.COMPLETED else "failed",
        )
    # 04 §10.8: a delivered version is scored, and fixed up to the readiness target.
    await readiness.after_run(session, run)


async def _analyze(session: AsyncSession, run: ExecutionRun, now: datetime) -> TickResult:
    """An ``analyze`` run (13 §2.9) has no plan: one job does the work and leaves its outcome
    in ``summary["analysis"]``; the run ends with it."""
    outcome = (run.summary or {}).get("analysis")
    key = f"analyze:{run.id}"
    if outcome is None:
        dead = await queue.dead_jobs(session, job_type=ANALYZE_JOB, keys=[key])
        if dead:  # 08 §A14: its deliveries ran out; do not queue it again
            outcome = {"problems": [f"The analysis job stopped: {dead[key].describe()}."]}
    if outcome is not None:
        problems = list(outcome.get("problems") or [])
        if problems:
            run.error = {"problems": problems[:20]}
            await _finish(session, run, R.FAILED, now, "internal_error")
        else:
            await _finish(session, run, R.COMPLETED, now)
        return TickResult(run.status, active=False)
    denial = await budgets.used_up(session, run)
    if denial is not None:  # 07 §7.6: the analyst spends from the same budgets
        await budgets.suspend(session, run, denial, now=now)
        return TickResult(run.status, active=False)
    if await guards.limit_reached(session, run):
        await guards.pause(session, run, now=now)
        return TickResult(run.status, active=False)
    if run.phase != "analyzing":
        run.phase = "analyzing"
    await queue.enqueue(
        session,
        job_type=ANALYZE_JOB,
        payload={"run_id": str(run.id)},
        organization_id=run.organization_id,
        queue="agents",
        dedupe_key=key,
        priority=70,
    )
    await _project_status(session, run)
    return TickResult(run.status, active=True)


async def _cancel(
    session: AsyncSession, run: ExecutionRun, tasks: list[ExecutionTask], now: datetime
) -> bool:
    """Returns True once the run reached its terminal state."""
    assert run.cancel_requested_at is not None
    grace_over = now - run.cancel_requested_at >= CANCEL_GRACE
    released: list[UUID] = []
    for task in tasks:
        if task.status in {T.PENDING, T.READY, T.RETRYING, T.WAITING} or (
            task.status == T.RUNNING and grace_over
        ):
            await set_task_status(session, task, T.CANCELLED, reason="run_cancelled", now=now)
            released.append(task.id)
    await release_leases(session, released, now)
    if any(t.status == T.RUNNING for t in tasks):
        return False
    if run.cancel_reason == WALL_CLOCK_REASON:
        await _finish(session, run, R.FAILED, now, WALL_CLOCK_REASON)
    else:
        await _finish(session, run, R.CANCELLED, now)
    return True


async def _pause(
    session: AsyncSession, run: ExecutionRun, tasks: list[ExecutionTask], now: datetime
) -> bool:
    if run.pause_mode == "now":
        returned = []
        for task in tasks:
            if task.status == T.RUNNING:
                await set_task_status(session, task, T.READY, reason="paused", now=now)
                task.attempt_count = max(0, task.attempt_count - 1)  # not counted (08 §A11)
                returned.append(task.id)
        await release_leases(session, returned, now)
    if any(t.status == T.RUNNING for t in tasks):
        return False
    await set_run_status(session, run, R.PAUSED, now=now)
    await _project_status(session, run)
    return True


DELETION_CANCELS = frozenset({"project_deleted", "organization_deleted"})


async def _project_status(session: AsyncSession, run: ExecutionRun) -> None:
    """08 §A4: keep ``projects.status`` in step with the run. A test run only observes the
    code: the project stays what its last build made it."""
    if run.kind == "test":
        return
    if run.status == R.RUNNING:
        status = run.phase or "planning"
        await session.execute(
            text(
                "UPDATE projects SET status = :s, paused_from_status = NULL "
                "WHERE id = :p AND status IS DISTINCT FROM :s"
            ),
            {"s": status, "p": run.project_id},
        )
    elif run.status in SUSPENDED_RUN:
        await session.execute(
            text(
                "UPDATE projects SET paused_from_status = status, status = 'paused' "
                "WHERE id = :p AND status <> 'paused'"
            ),
            {"p": run.project_id},
        )
    elif run.status in {R.COMPLETED, R.FAILED}:
        await session.execute(
            text("UPDATE projects SET status = :s, paused_from_status = NULL WHERE id = :p"),
            {"s": run.status, "p": run.project_id},
        )
    elif run.status == R.CANCELLED and run.cancel_reason in DELETION_CANCELS:
        # 05 §11: a run the deletion cancelled leaves the project paused, so once restored it
        # shows what was interrupted (the run can be continued) rather than looking finished.
        await session.execute(
            text(
                "UPDATE projects SET paused_from_status = COALESCE(:phase, 'planning'), "
                "status = 'paused' WHERE id = :p"
            ),
            {"p": run.project_id, "phase": run.phase},
        )
    elif run.status == R.CANCELLED:
        await session.execute(
            text(
                "UPDATE projects SET paused_from_status = NULL, status = CASE WHEN EXISTS ("
                "SELECT 1 FROM execution_runs r WHERE r.project_id = :p AND r.status = 'completed'"
                ") THEN 'completed' ELSE 'created' END WHERE id = :p"
            ),
            {"p": run.project_id},
        )


async def _advance_phase(
    session: AsyncSession, run: ExecutionRun, tasks: list[ExecutionTask]
) -> None:
    running = [t.task_type for t in tasks if t.status == T.RUNNING]
    phase: str | None
    if "debug_failure" in running:
        phase = "debugging"
    else:
        phases = [PHASE_OF_TYPE[t] for t in running if t in PHASE_OF_TYPE]
        current = run.phase if run.phase in PHASE_ORDER else None
        candidates = [p for p in (*phases, current) if p is not None]
        phase = max(candidates, key=PHASE_ORDER.index) if candidates else None
        if phase is None and run.plan_version > 0:
            phase = "developing"
    if phase is not None and phase != run.phase:
        old = run.phase
        run.phase = phase
        await emit_run(session, run, "run.phase_changed", **{"from": old, "to": phase})
    await _project_status(session, run)


def _run_limit(params: dict[str, Any] | None, limits: Limits) -> int:
    """The running tasks a run may have: the project limit, or the run's own lower
    ``options.max_parallel_tasks`` (13 §2.9)."""
    per_project = limits.running_per_project
    wanted = ((params or {}).get("options") or {}).get("max_parallel_tasks")
    if isinstance(wanted, int) and wanted > 0:
        per_project = min(per_project, wanted)
    return per_project


_DEMANDS = text(
    """
    SELECT t.run_id, r.started_at, r.params,
           count(*) FILTER (WHERE t.status = 'running') AS running,
           count(*) FILTER (WHERE t.status = 'ready'
                            OR (t.status = 'retrying' AND t.retry_at <= :now)) AS ready
    FROM execution_tasks t JOIN execution_runs r ON r.id = t.run_id
    WHERE t.organization_id = :org AND r.status = 'running' AND r.id <> :run
      AND t.status IN ('running', 'ready', 'retrying')
    GROUP BY t.run_id, r.started_at, r.params
    """
)


async def _fair_share(
    session: AsyncSession, run: ExecutionRun, limits: Limits, mine: int, running: int, now: datetime
) -> int:
    """This run's fair share of the organization's running tasks (P8,
    :func:`~aifp.orchestrator.scheduler.fair_shares`): the other running runs want what runs and
    what is ready to start (at most their own limit); this one as much as it may run. The runs
    with fewer tasks running, then the older ones, are first in line for an odd slot."""
    demands: dict[UUID, int] = {run.id: mine}
    line: list[tuple[int, datetime, UUID]] = [(running, run.started_at or now, run.id)]
    for row in await session.execute(
        _DEMANDS, {"org": run.organization_id, "run": run.id, "now": now}
    ):
        demands[row.run_id] = min(int(row.running) + int(row.ready), _run_limit(row.params, limits))
        line.append((int(row.running), row.started_at or now, row.run_id))
    order = [run_id for *_, run_id in sorted(line, key=lambda item: (item[0], item[1]))]
    return fair_shares(limits.running_per_org, demands, order)[run.id]


async def _capacity(
    session: AsyncSession, run: ExecutionRun, limits: Limits, now: datetime | None = None
) -> int:
    """Free slots: the project and organization limits (08 §A6.2), the run's own
    ``options.max_parallel_tasks`` (13 §2.9; one active run per project, so the project's running
    tasks are this run's), and the run's fair share of the organization's slots when other runs
    want them too (:func:`_fair_share`). Counted under the organization's dispatch lock, so that
    two runs' ticks never decide on the same free slot."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"aifp:dispatch:{run.organization_id}"},
    )
    per_project = _run_limit(run.params, limits)
    running_project = await session.scalar(
        select(func.count())
        .select_from(ExecutionTask)
        .where(ExecutionTask.project_id == run.project_id, ExecutionTask.status == T.RUNNING.value)
    )
    running_org = await session.scalar(
        select(func.count())
        .select_from(ExecutionTask)
        .where(
            ExecutionTask.organization_id == run.organization_id,
            ExecutionTask.status == T.RUNNING.value,
        )
    )
    host = limits.free_on_host if limits.free_on_host is not None else per_project
    share = await _fair_share(
        session, run, limits, per_project, int(running_project or 0), now or _utcnow()
    )
    return max(
        0,
        min(
            per_project - int(running_project or 0),
            limits.running_per_org - int(running_org or 0),
            host,
            share - int(running_project or 0),
        ),
    )


async def _discount_outage(session: AsyncSession, run: ExecutionRun, now: datetime) -> None:
    """Move the wall clock's start past a stretch with no tick at all (see :data:`OUTAGE`).

    The 10-build load test of P10 slice 19 lost every run to ``wall_clock_exceeded`` when the
    host slept for 22 hours in the middle of the builds. Only the part of the gap after
    ``started_at`` counts, so a resume (which moves ``started_at`` itself) is not credited twice.
    """
    summary = dict(run.summary or {})
    seen = summary.get(TICKED_AT)
    last = datetime.fromisoformat(seen) if isinstance(seen, str) else None
    if last is not None and run.started_at is not None:
        gap = now - max(last, run.started_at)
        if gap > OUTAGE:
            run.started_at += gap
            await emit_run(
                session, run, "run.clock_paused",
                gap_s=round(gap.total_seconds()), since=last.isoformat(),
            )  # fmt: skip
    if last is None or now - last >= TICK_MARK:
        run.summary = {**summary, TICKED_AT: now.isoformat()}


def over_wall_clock(run: ExecutionRun, tasks: list[ExecutionTask], now: datetime) -> bool:
    """Whether the run has used its wall clock (``execution_runs.wall_clock_limit_s``, counted
    from ``started_at``, which a resume or a continuation moves).

    The wall clock bounds the build: the planned tasks and what they insert (change requests,
    conflict resolutions, re-planned tasks). Once every one of them is over, only the checkpoints
    are left, their gates and the ``debug``-inserted tasks that fix them, and these are bounded
    by their own rules (:data:`aifp.orchestrator.checkpoints.MAX_DEBUG_CYCLES` and stagnation):
    the run is not cancelled then, so a build whose code is done is never thrown away while its
    last checkpoint is being validated (a real build was, after all of its 160 tasks, and needed
    a person to continue it). :data:`CHECKPOINT_WALL_CLOCK_FACTOR` times the wall clock still
    ends any run, should a checkpoint never settle."""
    elapsed = now - (run.started_at or now)
    limit = timedelta(seconds=run.wall_clock_limit_s)
    if elapsed <= limit:
        return False
    if elapsed > limit * CHECKPOINT_WALL_CLOCK_FACTOR or run.plan_version == 0 or not tasks:
        return True
    return any(t.inserted_cause != "debug" and t.status not in TERMINAL_TASK for t in tasks)


async def tick(
    session: AsyncSession,
    run_id: UUID,
    *,
    now: datetime | None = None,
    limits: Limits | None = None,
    conditions: ConditionContext | None = None,
    hold: str | None = None,
) -> TickResult:
    """``hold``: why new task attempts must wait now (:mod:`aifp.sandbox.health`), or None."""
    now = now or _utcnow()
    limits = limits or Limits()
    run = await session.scalar(
        select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
    )
    if run is None or run.status in TERMINAL_RUN:
        return TickResult(run.status if run else "missing", active=False)
    tasks = await _tasks(session, run.id)

    if run.status == R.QUEUED:
        if run.cancel_requested_at is not None:
            await _cancel(session, run, tasks, now)
            return TickResult(run.status, active=False)
        await set_run_status(session, run, R.RUNNING, now=now)

    if run.status in SUSPENDED_RUN:
        if run.cancel_requested_at is not None and await _cancel(session, run, tasks, now):
            return TickResult(run.status, active=False)
        return TickResult(run.status, active=False)

    await _discount_outage(session, run, now)
    if run.cancel_requested_at is None and over_wall_clock(run, tasks, now):
        run.cancel_requested_at = now
        run.cancel_reason = WALL_CLOCK_REASON
        await emit_run(session, run, "run.cancel_requested", reason=WALL_CLOCK_REASON)
    if run.cancel_requested_at is not None:
        done = await _cancel(session, run, tasks, now)
        return TickResult(run.status, active=not done)
    if run.pause_requested_at is not None:
        done = await _pause(session, run, tasks, now)
        return TickResult(run.status, active=not done)
    if run.plan_version == 0:
        if run.kind == "analyze":
            return await _analyze(session, run, now)
        if run.kind in PLANNING_KINDS:
            plan_key = f"plan:{run.id}"
            dead = await queue.dead_jobs(session, job_type=PLAN_JOB, keys=[plan_key])
            if dead:  # 08 §A14: the planner's deliveries ran out; do not queue it again
                run.error = {"problems": [f"The planner job stopped: {dead[plan_key].describe()}."]}
                await _finish(session, run, R.FAILED, now, "planning_failed")
                return TickResult(run.status, active=False)
            denial = await budgets.used_up(session, run)
            if denial is not None:  # 07 §7.6: planning spends from the same budgets
                await budgets.suspend(session, run, denial, now=now)
                return TickResult(run.status, active=False)
            if await guards.limit_reached(session, run):  # 07 §7.7: and counts as calls
                await guards.pause(session, run, now=now)
                return TickResult(run.status, active=False)
            # The planner job (04 §10); deduplicated while one is queued or running.
            await queue.enqueue(
                session,
                job_type=PLAN_JOB,
                payload={"run_id": str(run.id)},
                organization_id=run.organization_id,
                queue="agents",
                dedupe_key=plan_key,
                priority=70,
            )
        await _project_status(session, run)
        return TickResult(run.status, active=True)

    # Serialise lease decisions per project (05 §5.2) before reading the lease set.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text), 0))"),
        {"p": str(run.project_id)},
    )
    # Tasks waiting on change-request or conflict follow-ups resume, complete or block first,
    # so a resumed task is scheduled in this same tick (04 §9.3, 08 §A15.3).
    await followups.advance(session, run, tasks, now)
    # Unanswered questions past their deadline block their tasks (04 §9.4, 08 §A9).
    await questions.expire(session, run, tasks, now)
    # Running tasks whose job died without settling them retry or fail (08 §A14).
    await recovery.recover_tasks(session, tasks, now)
    edges = [
        (row[0], row[1], row[2])
        for row in await session.execute(
            select(
                TaskDependency.task_id, TaskDependency.depends_on_task_id, TaskDependency.kind
            ).where(TaskDependency.run_id == run.id)
        )
    ]
    leases = await session.execute(
        select(FileLease.task_id, FileLease.path_glob).where(
            FileLease.project_id == run.project_id,
            FileLease.released_at.is_(None),
            FileLease.expires_at > now,
        )
    )
    by_id = {t.id: t for t in tasks}
    # 07 §7.6-7.7: nothing new starts on a used-up budget or call limit (statuses still settle).
    denial = await budgets.used_up(session, run)
    limited = denial is None and await guards.limit_reached(session, run)
    # 07 §7.2: a role that used its tokens for the run starts nothing new.
    used_up = {} if denial is not None or limited else await guards.roles_used_up(session, run)
    held = frozenset(t.id for t in tasks if t.role in used_up)
    snapshot = Snapshot(
        tasks={
            t.id: TaskNode(
                id=t.id,
                key=t.task_key,
                status=TaskStatus(t.status),
                priority=t.priority,
                critical_path=t.critical_path,
                seq=int(t.spec.get("seq", i)) if isinstance(t.spec, dict) else i,
                owned_paths=tuple(t.owned_paths),
                condition=t.condition,
                retry_at=t.retry_at,
                is_mandatory=t.is_mandatory,
            )
            for i, t in enumerate(tasks)
        },
        edges=tuple(DepEdge(row[0], row[1], cast(EdgeKind, row[2])) for row in edges),
        now=now,
        free_slots=await _capacity(session, run, limits, now),
        active_leases=tuple((row[0], row[1]) for row in leases),
        dispatch_allowed=denial is None and not limited and hold is None,
        conditions=conditions or ConditionContext(mode=run.kind),
        held_back=held,
    )
    decision = decide(snapshot)
    held_ready = sorted(
        (by_id[t] for t in held if decision.statuses.get(t) is T.READY), key=lambda t: t.task_key
    )
    if held_ready:  # the run pauses for a higher limit: nothing else starts in this tick either
        decision = decide(replace(snapshot, dispatch_allowed=False))
    for change in decision.changes:
        await set_task_status(
            session, by_id[change.task_id], change.new, reason=change.reason, now=now
        )
    if (denial is not None or limited) and any(s is T.READY for s in decision.statuses.values()):
        # Work is waiting to start: the run waits for the budget (approval or a raise) or for a
        # higher call limit.
        if denial is not None:
            await budgets.suspend(session, run, denial, now=now)
        else:
            await guards.pause(session, run, now=now)
        await session.flush()
        return TickResult(run.status, active=False, changed=len(decision.changes))
    if held_ready:
        role = held_ready[0].role
        used, limit = used_up[role]
        await guards.pause_for_role(session, run, role, limit=limit, needed=used + 1, now=now)
        await session.flush()
        return TickResult(run.status, active=False, changed=len(decision.changes))
    for task_id in decision.dispatch:
        await _dispatch(session, run, by_id[task_id], now)
    waiting = any(s is T.READY for s in decision.statuses.values())
    await _note_hold(session, run, hold if waiting else None, now)

    counts: dict[str, int] = {}
    for task in tasks:
        counts[task.status] = counts.get(task.status, 0) + 1
    # Tasks that wait for a person (a question or an approval), not for another task's fix: the
    # run controls show them, or a run stalled on a question looks like one that is working.
    for_person = sum(
        1 for t in tasks if t.status == "waiting" and t.wait_reason in {"human_input", "approval"}
    )
    summary: dict[str, Any] = {"total": len(tasks), "by_status": counts}
    if for_person:
        summary["waiting_for_person"] = for_person
    run.summary = {**(run.summary or {}), "tasks": summary}

    gated = await checkpoints.advance(session, run, tasks, decision.outcome)
    if gated == "failed":
        await _finish(session, run, R.FAILED, now, "mandatory_gate_failed")
    elif gated == "completed" or (gated is None and decision.outcome == "completed"):
        await _finish(session, run, R.COMPLETED, now)
    elif await replan.observe(session, run, tasks, edges, decision.outcome, now):
        await _advance_phase(session, run, tasks)  # a triage round is pending (04 §10.1)
    elif gated is None and decision.outcome in {"failed", "stuck"}:
        last = replan.state_of(run).get("last")
        if last:
            run.error = {**(run.error or {}), "triage": last}
        await _finish(session, run, R.FAILED, now, "all_blocked")
    else:
        await _advance_phase(session, run, tasks)
    if run.kind == "migrate":  # the migration job's stage and modules (15 §4)
        await migration_progress.sync(
            session,
            run_id=run.id,
            tasks=[(t.task_type, t.status, t.inserted_cause) for t in tasks],
            completed=run.status == R.COMPLETED,
            summary=run.summary,
        )
    await session.flush()
    return TickResult(
        run.status,
        active=run.status == R.RUNNING,
        dispatched=decision.dispatch,
        changed=len(decision.changes),
    )


async def _note_hold(
    session: AsyncSession, run: ExecutionRun, reason: str | None, now: datetime
) -> None:
    """Show why ready tasks do not start (``summary.dispatch_hold``), or that they do again."""
    current = (run.summary or {}).get(DISPATCH_HOLD)
    if reason is None:
        if current is not None:
            run.summary = {k: v for k, v in (run.summary or {}).items() if k != DISPATCH_HOLD}
            await emit_run(session, run, "run.dispatch_resumed", held=current)
        return
    if isinstance(current, dict) and current.get("reason") == reason:
        return
    since = current.get("since") if isinstance(current, dict) else None
    held = {"reason": reason, "since": since or now.isoformat()}
    run.summary = {**(run.summary or {}), DISPATCH_HOLD: held}
    await emit_run(session, run, "run.dispatch_held", **held)


async def _dispatch(
    session: AsyncSession, run: ExecutionRun, task: ExecutionTask, now: datetime
) -> None:
    """Leases, the counted attempt and the ``task_execute`` job, in the tick's transaction."""
    task.attempt_count += 1
    for glob in task.owned_paths:
        session.add(
            FileLease(
                id=uuid7(),
                organization_id=task.organization_id,
                project_id=task.project_id,
                run_id=task.run_id,
                task_id=task.id,
                path_glob=glob,
                expires_at=now + LEASE_TTL,
            )
        )
    await queue.enqueue(
        session,
        job_type=TASK_EXECUTE_JOB,
        payload={
            "run_id": str(run.id),
            "task_id": str(task.id),
            "attempt_no": task.attempt_count,
            "infra_retry": task.infra_retry_count,
        },
        organization_id=task.organization_id,
        queue="agents",
        dedupe_key=f"{task.id}:{task.attempt_count}:{task.infra_retry_count}",
        priority=task.priority,
    )
