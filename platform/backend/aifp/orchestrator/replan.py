"""Triage and re-planning of failing runs (04 §10.1 rows 3-5, 08 §A6.3 ``triage_blocked``).

**When** (:func:`observe`, called by the tick). A mandatory task failed or blocked since the last
triage (a new task, or a new attempt of a known one), and either

- the run is stuck: nothing is ready, running, retrying or waiting (row 5, ``blocked_run``); or
- at least 30% of the tasks at one dependency depth failed or blocked (row 3,
  ``layer_failures``). Independent work keeps running meanwhile.

A conflict that an integrator cannot resolve arrives the same way (row 4): the resolution task
fails and blocks the task that waits for it. There are at most :data:`MAX_TRIAGES` rounds per
run. While a round is pending the run does not fail; a round nobody answers within
:data:`TRIAGE_TIMEOUT` is dropped.

**What.** The ``run_triage`` job (:mod:`aifp.agents.triage`) asks the orchestrator role for a
:class:`TriageReport`: a diagnosis of the failing tasks and either ``no_replan`` or a re-plan
diff. Completed tasks are immutable and running or waiting work is never touched. The diff may:

- ``add`` tasks (cause ``replan``), with the planner's task schema;
- ``modify`` pending, ready, retrying, failed or blocked tasks. The task goes back to ``pending``
  with fresh attempts and a fresh total time (08 §A9), and the tasks it blocked reopen with it;
- ``remove`` such tasks. Open ones are cancelled, failed ones stay failed, and neither stays
  mandatory.

:func:`check` validates a diff against the current graph (pure; rules R1-R6, fed back to the
model like the planner's V rules). :func:`settle` checks it again under the run lock and applies
it in one transaction with ``plan_version + 1``, so a stale proposal is refused rather than half
applied. State lives in ``execution_runs.summary["triage"]``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.ids import uuid7
from aifp.events import service as events
from aifp.jobs import queue
from aifp.orchestrator import tasktime
from aifp.orchestrator.models import ExecutionRun, ExecutionTask, TaskDependency
from aifp.orchestrator.plan import (
    GATE_TYPES,
    MAX_TASKS,
    TASK_ROLES,
    WEIGHTS,
    Edge,
    PlannedTask,
    PlanRejectedError,
    topological_order,
)
from aifp.orchestrator.service import emit_run, emit_task, set_task_status, wake
from aifp.orchestrator.states import (
    FAILED_TASK,
    SATISFIED_TASK,
    TERMINAL_RUN,
    TERMINAL_TASK,
    TaskStatus,
)

T = TaskStatus
TRIAGE_JOB = "run_triage"
# Re-plan rounds per run: a large build (hundreds of tasks) meets more than two failures it can
# re-plan around; each round still needs a new failing task (or a new attempt of one).
MAX_TRIAGES = 6
LAYER_SHARE = 0.3
TRIAGE_TIMEOUT = timedelta(minutes=15)
FRESH_ATTEMPTS = 3
MAX_ATTEMPTS = 10  # also the manual retry's ceiling
EDITABLE = frozenset({T.PENDING, T.READY, T.RETRYING, T.FAILED, T.BLOCKED})
FAILING = frozenset({T.FAILED, T.BLOCKED})
OPEN = frozenset({T.PENDING, T.READY, T.RETRYING})  # removing these cancels them
CAUSES = {
    "blocked_run": "the run is stuck: no task can run until the plan changes",
    "layer_failures": "at least 30% of the tasks at one dependency depth failed or are blocked",
}

EdgeRow = tuple[UUID, UUID, str]


class TaskChange(BaseModel):
    """A ``modify`` entry: the task's key and only the fields that change."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    key: str = Field(max_length=80)
    title: str | None = Field(default=None, min_length=1, max_length=160)
    spec: str | None = Field(default=None, min_length=1, max_length=8000)
    owned_paths: tuple[str, ...] | None = Field(default=None, max_length=40)
    depends_on: tuple[str, ...] | None = None
    gates: tuple[Literal[GATE_TYPES], ...] | None = None  # type: ignore[valid-type]
    priority: int | None = Field(default=None, ge=0, le=100)

    def changes(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"key"}, exclude_none=True)


class Diagnosis(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    task: str = Field(max_length=80)
    cause: str = Field(max_length=2000)


class TriageReport(BaseModel):
    """The ``triage_report`` the orchestrator role answers with (04 §10.1)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    decision: Literal["replan", "no_replan"]
    summary: str = Field(min_length=1, max_length=4000)
    diagnosis: tuple[Diagnosis, ...] = Field(default=(), max_length=50)
    add: tuple[PlannedTask, ...] = Field(default=(), max_length=20)
    modify: tuple[TaskChange, ...] = Field(default=(), max_length=50)
    remove: tuple[str, ...] = Field(default=(), max_length=50)

    def diff(self) -> dict[str, Any]:
        """The ``replan_diff`` (04 §10.1): add / modify / remove."""
        return {
            "add": [t.model_dump(mode="json", exclude_none=True) for t in self.add],
            "modify": [{"key": c.key, **c.changes()} for c in self.modify],
            "remove": list(self.remove),
        }

    def note_for(self, key: str) -> str | None:
        causes = [d.cause for d in self.diagnosis if d.task == key]
        return "\n".join(causes)[:2000] if causes else None


@dataclass(frozen=True, slots=True)
class GraphTask:
    """One task of the run as the triage sees it."""

    key: str
    role: str
    task_type: str
    title: str
    goal: str
    status: TaskStatus
    depends_on: tuple[str, ...]  # hard edges
    after: tuple[str, ...]  # order and on_failure edges
    owned_paths: tuple[str, ...]
    gates: tuple[str, ...]
    priority: int
    attempts: int
    max_attempts: int
    is_mandatory: bool
    inserted_cause: str
    blocked_reason: str | None
    last_error: str | None
    complexity: str | None


def _error_text(error: dict[str, Any] | None) -> str | None:
    if not error:
        return None
    text_ = str(error.get("error_class") or "error")
    if error.get("message"):
        text_ += f": {error['message']}"
    for gate in error.get("gates") or []:
        if not isinstance(gate, dict):
            continue
        blockers = [b for b in gate.get("blockers") or [] if isinstance(b, dict)]
        first = blockers[0].get("summary", "") if blockers else ""
        text_ += f"; gate {gate.get('gate_type', '?')} {gate.get('status', '')}: {first}"
    return text_


def graph_of(tasks: Sequence[ExecutionTask], edges: Iterable[EdgeRow]) -> list[GraphTask]:
    keys = {t.id: t.task_key for t in tasks}
    hard: dict[UUID, list[str]] = {}
    other: dict[UUID, list[str]] = {}
    for task_id, upstream, kind in edges:
        if task_id in keys and upstream in keys:
            (hard if kind == "hard" else other).setdefault(task_id, []).append(keys[upstream])
    return [
        GraphTask(
            key=t.task_key,
            role=t.role,
            task_type=t.task_type,
            title=t.title,
            goal=str((t.spec or {}).get("goal", "")),
            status=TaskStatus(t.status),
            depends_on=tuple(hard.get(t.id, ())),
            after=tuple(other.get(t.id, ())),
            owned_paths=tuple(t.owned_paths),
            gates=tuple(t.gates),
            priority=t.priority,
            attempts=t.attempt_count,
            max_attempts=t.max_attempts,
            is_mandatory=t.is_mandatory,
            inserted_cause=t.inserted_cause,
            blocked_reason=t.blocked_reason,
            last_error=_error_text(t.last_error),
            complexity=(t.estimate or {}).get("complexity"),
        )
        for t in tasks
    ]


# --- validation (pure) --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CheckedReplan:
    report: TriageReport
    reopened: tuple[str, ...]  # modified tasks that were failed or blocked
    unblocked: tuple[str, ...]  # tasks blocked by a reopened task, reopened with it
    cancelled: tuple[str, ...]  # removed open tasks
    retired: tuple[str, ...]  # removed failed or blocked tasks: they stay as they are
    edges: tuple[Edge, ...]  # every edge of the resulting graph
    critical_path: dict[str, int]


def check(graph: Sequence[GraphTask], report: TriageReport) -> CheckedReplan:
    """Validate a ``replan`` answer against the run's current graph (rules R1-R6).

    Raises :class:`PlanRejectedError` with every problem; ``no_replan`` answers are not checked."""
    by_key = {t.key: t for t in graph}
    problems: list[str] = []
    if not (report.add or report.modify or report.remove):
        problems.append("R1 a replan needs at least one added, changed or removed task")
    added: dict[str, PlannedTask] = {}
    for new in report.add:
        if new.key in by_key or new.key in added:
            problems.append(f"R2 {new.key}: a task with this key already exists")
        if new.role not in TASK_ROLES[new.task_type]:
            allowed = ", ".join(TASK_ROLES[new.task_type])
            problems.append(f"R2 {new.key}: role {new.role} cannot do {new.task_type} ({allowed})")
        added[new.key] = new
    changed = {c.key: c for c in report.modify}
    removed = set(report.remove)
    targets = [c.key for c in report.modify] + list(report.remove)
    for key in sorted({k for k in targets if targets.count(k) > 1}):
        problems.append(f"R3 {key}: a task can be changed or removed once")
    for key in dict.fromkeys(targets):
        task = by_key.get(key)
        if task is None:
            problems.append(f"R3 {key}: there is no such task")
        elif task.inserted_cause == "debug":
            problems.append(f"R3 {key}: debugging tasks belong to their checkpoint")
        elif task.status not in EDITABLE:
            problems.append(
                f"R3 {key}: it is {task.status}; completed, running and waiting tasks are fixed"
            )
    for change in report.modify:
        task = by_key.get(change.key)
        if task is None:
            continue
        if not change.changes() and task.status not in FAILING:  # empty = retry as it is
            problems.append(f"R3 {change.key}: the change is empty")
        elif task.attempts >= MAX_ATTEMPTS:
            problems.append(
                f"R3 {change.key}: it used all {MAX_ATTEMPTS} attempts; remove it, add a new task"
            )
    if len(by_key) + len(added) > MAX_TASKS:
        problems.append(f"R1 a run has at most {MAX_TASKS} tasks")
    if problems:
        raise PlanRejectedError(problems)

    deps = {t.key: t.depends_on for t in graph}
    deps.update({k: c.depends_on for k, c in changed.items() if c.depends_on is not None})
    deps.update({k: t.depends_on for k, t in added.items()})
    reopened = {k for k in changed if by_key[k].status in FAILING}
    unblocked: set[str] = set()
    frontier = list(changed)
    while frontier:  # dependents blocked by a task that now reopens reopen with it
        upstream = frontier.pop()
        for task in graph:
            reason = task.blocked_reason or ""
            if (
                task.status is T.BLOCKED
                and task.key not in changed
                and task.key not in removed
                and task.key not in unblocked
                and upstream in task.depends_on
                and reason.startswith("dependency_")
                and reason.endswith(f":{upstream}")
            ):
                unblocked.add(task.key)
                frontier.append(task.key)

    def dead(key: str) -> str | None:
        """Why a task cannot satisfy a dependency after this re-plan, or None."""
        if key in added or key in reopened or key in unblocked:
            return None
        if key in removed:
            return "removed by this re-plan"
        status = by_key[key].status
        return str(status) if status in FAILED_TASK else None

    for key in [*added, *changed]:
        for dep in deps[key]:
            if dep == key:
                problems.append(f"R4 {key}: a task cannot depend on itself")
            elif dep not in by_key and dep not in added:
                problems.append(f"R4 {key}: unknown dependency {dep}")
            elif (why := dead(dep)) is not None:
                problems.append(f"R4 {key}: depends on {dep}, which is {why}")
    for task in graph:
        if task.key in changed or task.key in removed or dead(task.key) is not None:
            continue
        if task.status in SATISFIED_TASK:
            continue
        for dep in task.depends_on:
            if dep in removed:
                problems.append(
                    f"R4 {task.key}: depends on {dep}, which this re-plan removes; change "
                    f"{task.key}'s depends_on or remove it too"
                )
    for task in graph:
        if (
            task.status in FAILING
            and task.is_mandatory
            and task.inserted_cause != "debug"
            and task.key not in removed
            and task.key not in reopened
            and task.key not in unblocked
        ):
            problems.append(
                f"R6 {task.key} stays {task.status}: change it to try again, or remove it"
            )
    if problems:
        raise PlanRejectedError(problems)

    keys = [t.key for t in graph] + list(added)
    edges = [Edge(key, dep) for key in keys for dep in dict.fromkeys(deps[key])]
    for task in graph:
        edges += [Edge(task.key, dep, "order") for dep in task.after if dep not in deps[task.key]]
    if topological_order(keys, edges) is None:
        raise PlanRejectedError(["R5 the dependency graph would have a cycle"])
    complexity = {t.key: t.complexity for t in graph}
    complexity.update({k: t.estimate.complexity if t.estimate else None for k, t in added.items()})
    return CheckedReplan(
        report=report,
        reopened=tuple(sorted(reopened)),
        unblocked=tuple(sorted(unblocked)),
        cancelled=tuple(sorted(k for k in removed if by_key[k].status in OPEN)),
        retired=tuple(sorted(k for k in removed if by_key[k].status in FAILING)),
        edges=tuple(edges),
        critical_path=_critical_paths(keys, edges, complexity),
    )


def _critical_paths(
    keys: list[str], edges: list[Edge], complexity: dict[str, str | None]
) -> dict[str, int]:
    order = topological_order(keys, edges)
    assert order is not None
    dependents: dict[str, list[str]] = {k: [] for k in keys}
    for edge in edges:
        dependents[edge.depends_on].append(edge.task)
    path: dict[str, int] = {}
    for key in reversed(order):
        weight = WEIGHTS.get(complexity.get(key) or "m", 2)
        path[key] = weight + max((path[d] for d in dependents[key]), default=0)
    return path


# --- triggers (the tick) ------------------------------------------------------------------------


def state_of(run: ExecutionRun) -> dict[str, Any]:
    return dict((run.summary or {}).get("triage") or {})


def _save(run: ExecutionRun, state: dict[str, Any]) -> None:
    run.summary = {**(run.summary or {}), "triage": state}


def _failing(tasks: Sequence[ExecutionTask]) -> dict[str, int]:
    """Mandatory failed or blocked tasks (debugging tasks belong to their checkpoint)."""
    return {
        t.task_key: t.attempt_count
        for t in tasks
        if t.status in FAILING and t.is_mandatory and t.inserted_cause != "debug"
    }


def layer_failures(tasks: Sequence[ExecutionTask], edges: Sequence[EdgeRow]) -> bool:
    """Row 3: some dependency depth has at least :data:`LAYER_SHARE` failed or blocked tasks."""
    counted = {t.id: t for t in tasks if t.inserted_cause != "debug"}
    upstream: dict[UUID, list[UUID]] = {}
    for task_id, dep, _ in edges:
        if task_id in counted and dep in counted:
            upstream.setdefault(task_id, []).append(dep)
    depth: dict[UUID, int] = {}

    def depth_of(task_id: UUID, trail: frozenset[UUID] = frozenset()) -> int:
        if task_id not in depth:
            ups = [u for u in upstream.get(task_id, []) if u not in trail]
            depth[task_id] = 1 + max((depth_of(u, trail | {task_id}) for u in ups), default=-1)
        return depth[task_id]

    layers: dict[int, list[ExecutionTask]] = {}
    for task_id, task in counted.items():
        layers.setdefault(depth_of(task_id), []).append(task)
    return any(
        sum(t.status in FAILING for t in layer) >= LAYER_SHARE * len(layer)
        for layer in layers.values()
    )


async def observe(
    session: AsyncSession,
    run: ExecutionRun,
    tasks: Sequence[ExecutionTask],
    edges: Sequence[EdgeRow],
    outcome: str,
    now: datetime,
) -> bool:
    """Request a triage round when one is due. True while a round is pending: the run must not
    fail meanwhile."""
    state = state_of(run)
    pending = state.get("pending")
    if pending:
        key = f"triage:{run.id}:{pending['round']}"
        dead = await queue.dead_jobs(session, job_type=TRIAGE_JOB, keys=[key])
        requested = datetime.fromisoformat(pending["requested_at"])
        if not dead and now - requested < TRIAGE_TIMEOUT:
            return True
        decision, why = (
            ("job_dead", f"The triage job stopped: {dead[key].describe()}.")
            if dead
            else ("timed_out", "Nobody answered the triage.")
        )
        state = _record(state, pending["round"], decision, why)
        _save(run, state)
        await emit_run(session, run, "run.triaged", round=pending["round"], decision=decision)
    if run.kind == "plan":
        return False
    failing = _failing(tasks)
    seen: dict[str, int] = dict(state.get("seen") or {})
    fresh = sorted(k for k, attempts in failing.items() if seen.get(k) != attempts)
    rounds = int(state.get("rounds", 0))
    if not fresh or rounds >= MAX_TRIAGES:
        return False
    if outcome in {"failed", "stuck"}:
        cause = "blocked_run"
    elif layer_failures(tasks, edges):
        cause = "layer_failures"
    else:
        return False
    round_no = rounds + 1
    await queue.enqueue(
        session,
        job_type=TRIAGE_JOB,
        payload={"run_id": str(run.id), "round": round_no},
        organization_id=run.organization_id,
        queue="agents",
        dedupe_key=f"triage:{run.id}:{round_no}",
        priority=75,
    )
    state.update(
        rounds=round_no,
        seen={**seen, **failing},
        pending={
            "round": round_no,
            "cause": cause,
            "tasks": fresh,
            "requested_at": now.isoformat(),
        },
    )
    _save(run, state)
    await emit_run(session, run, "run.triage_requested", round=round_no, cause=cause, tasks=fresh)
    return True


async def apply_approved(
    session: AsyncSession,
    run: ExecutionRun,
    report: TriageReport,
    round_no: int,
    *,
    now: datetime | None = None,
) -> int:
    """Apply a re-plan a person approved (08 §A12); returns the new plan version.

    The diff is checked again against the graph as it is now; :class:`PlanRejectedError` when it
    no longer fits (nothing is applied). The run row is locked by the caller."""
    tasks, edges = await load_graph(session, run, lock=True)
    checked = check(graph_of(tasks, edges), report)
    await _apply(session, run, tasks, edges, checked, round_no, now or datetime.now(UTC))
    _save(run, _record(state_of(run), round_no, "applied", report.summary, approved=True,
                       plan_version=run.plan_version, diff=report.diff()))  # fmt: skip
    await emit_run(session, run, "run.triaged", round=round_no, decision="applied",
                   summary=report.summary[:500])  # fmt: skip
    return run.plan_version


async def refuse_held(session: AsyncSession, run: ExecutionRun, round_no: int, status: str,
                      summary: str) -> None:  # fmt: skip
    """A held re-plan was rejected or expired: the run continues without it (04 §10.5)."""
    decision = f"replan_{status}"
    _save(run, _record(state_of(run), round_no, decision, summary))
    await emit_run(session, run, "run.triaged", round=round_no, decision=decision,
                   summary=summary[:500])  # fmt: skip


def give_back(run: ExecutionRun, round_no: int) -> bool:
    """A round whose triage a budget refused is not used up: its tasks count as fresh again and
    the round is requested anew once the run resumes (07 §7.6). False when it is not pending."""
    state = state_of(run)
    pending = state.get("pending") or {}
    if pending.get("round") != round_no:
        return False
    fresh = set(pending.get("tasks") or [])
    seen = {k: v for k, v in (state.get("seen") or {}).items() if k not in fresh}
    rounds = max(0, int(state.get("rounds", 0)) - 1)
    _save(run, {**state, "pending": None, "rounds": rounds, "seen": seen})
    return True


def _record(
    state: dict[str, Any], round_no: int, decision: str, summary: str, **extra: Any
) -> dict[str, Any]:
    last = {"round": round_no, "decision": decision, "summary": summary[:2000], **extra}
    history = [*(state.get("history") or []), last][-MAX_TRIAGES * 2 :]
    return {**state, "pending": None, "last": last, "history": history}


# --- applying an answer (the triage job) --------------------------------------------------------


async def load_graph(
    session: AsyncSession, run: ExecutionRun, *, lock: bool = False
) -> tuple[list[ExecutionTask], list[EdgeRow]]:
    """The run's tasks in the tick's order, and its edges. To ``lock``, lock the run row first."""
    query = (
        select(ExecutionTask)
        .where(ExecutionTask.run_id == run.id)
        .order_by(ExecutionTask.created_at, ExecutionTask.id)
    )
    tasks = list(await session.scalars(query.with_for_update() if lock else query))
    rows = await session.execute(
        select(
            TaskDependency.task_id, TaskDependency.depends_on_task_id, TaskDependency.kind
        ).where(TaskDependency.run_id == run.id)
    )
    return tasks, [(r[0], r[1], r[2]) for r in rows]


# Decides whether a checked re-plan waits for a person (08 §A12): an approval id to wait on,
# ``"later"`` to give the round back (the run is suspended), or ``None`` to apply it now.
Hold = Callable[
    [AsyncSession, ExecutionRun, CheckedReplan, int], Awaitable[UUID | Literal["later"] | None]
]


async def settle(
    session: AsyncSession,
    run_id: UUID,
    round_no: int,
    report: TriageReport | None,
    problems: Sequence[str] = (),
    *,
    now: datetime | None = None,
    hold: Hold | None = None,
) -> str:
    """Apply a triage round's answer. Returns ``applied``, ``awaiting_approval`` (``hold`` asked a
    person first), ``no_replan``, ``rejected`` (no valid answer, or the diff no longer fits the
    graph), ``deferred`` (the round was given back) or ``stale`` (the run moved on)."""
    now = now or datetime.now(UTC)
    run = await session.scalar(
        select(ExecutionRun).where(ExecutionRun.id == run_id).with_for_update()
    )
    if run is None or run.status in TERMINAL_RUN:
        return "stale"
    state = state_of(run)
    if (state.get("pending") or {}).get("round") != round_no:
        return "stale"
    tasks, edges = await load_graph(session, run, lock=True)
    summary = report.summary if report else "; ".join(problems) or "No valid answer."
    extra: dict[str, Any] = {}
    if report is None:
        decision = "rejected"
        extra["problems"] = list(problems)[:20]
    elif report.decision == "no_replan":
        decision = "no_replan"
    else:
        try:
            checked = check(graph_of(tasks, edges), report)
        except PlanRejectedError as exc:  # the graph changed since the answer was checked
            decision = "rejected"
            extra["problems"] = exc.problems[:20]
        else:
            held = await hold(session, run, checked, round_no) if hold is not None else None
            if held == "later":
                give_back(run, round_no)  # asked again once the run resumes
                await wake(session, run.id)
                return "deferred"
            if held is not None:
                decision = "awaiting_approval"
                extra["approval_id"] = str(held)
            else:
                await _apply(session, run, tasks, edges, checked, round_no, now)
                decision = "applied"
                extra["plan_version"] = run.plan_version
            extra["diff"] = report.diff()
    if report is not None:
        extra["diagnosis"] = [d.model_dump() for d in report.diagnosis[:20]]
    _save(run, _record(state_of(run), round_no, decision, summary, **extra))
    await emit_run(
        session, run, "run.triaged", round=round_no, decision=decision, summary=summary[:500]
    )
    await wake(session, run.id)
    return decision


async def _apply(
    session: AsyncSession,
    run: ExecutionRun,
    tasks: list[ExecutionTask],
    edges: list[EdgeRow],
    checked: CheckedReplan,
    round_no: int,
    now: datetime,
) -> None:
    report = checked.report
    by_key = {t.task_key: t for t in tasks}
    seq = max((int((t.spec or {}).get("seq", 0)) for t in tasks), default=0)
    note = f"Re-planned after triage round {round_no}: {report.summary}"[:2000]
    for i, planned in enumerate(report.add, start=1):
        task = ExecutionTask(
            id=uuid7(),
            organization_id=run.organization_id,
            project_id=run.project_id,
            run_id=run.id,
            task_key=planned.key,
            role=planned.role,
            task_type=planned.task_type,
            inserted_cause="replan",
            title=planned.title,
            spec={"goal": planned.spec, "seq": seq + i, "replan_note": note},
            requirement_keys=list(planned.requirements),
            owned_paths=list(planned.owned_paths),
            read_paths=list(planned.read_paths),
            gates=list(planned.gates),
            condition=planned.condition,
            priority=planned.priority,
            estimate=planned.estimate.model_dump(exclude_none=True) if planned.estimate else None,
            status=T.PENDING.value,
        )
        session.add(task)
        by_key[planned.key] = task
    await session.flush()

    for change in report.modify:
        task = by_key[change.key]
        if change.title is not None:
            task.title = change.title
        if change.owned_paths is not None:
            task.owned_paths = list(change.owned_paths)
        if change.gates is not None:
            task.gates = list(change.gates)
        if change.priority is not None:
            task.priority = change.priority
        spec = {**(task.spec or {}), "replan_note": report.note_for(change.key) or note}
        if change.spec is not None:
            spec["goal"] = change.spec
        task.spec = spec
        task.max_attempts = max(
            task.max_attempts, min(task.attempt_count + FRESH_ATTEMPTS, MAX_ATTEMPTS)
        )
        # A changed task starts a new failure history and a fresh total time (08 §A9).
        task.error_fingerprint = None
        await tasktime.grant(session, task, tasktime.DEFAULT_TASK_TIMEOUT_S)
        await _reopen(session, task, "replanned")
    for key in checked.unblocked:
        await _reopen(session, by_key[key], "upstream_replanned")
    for key in checked.cancelled:
        await set_task_status(session, by_key[key], T.CANCELLED, reason="replanned", now=now)
    for key in (*checked.cancelled, *checked.retired):
        by_key[key].is_mandatory = False

    # Edges: the hard dependencies of added and changed tasks are rewritten; order edges stay.
    ids = {k: t.id for k, t in by_key.items()}
    rewritten = {*(t.key for t in report.add), *(c.key for c in report.modify)}
    wanted = {
        (ids[e.task], ids[e.depends_on])
        for e in checked.edges
        if e.task in rewritten and e.kind == "hard"
    }
    rewritten_ids = {ids[k] for k in rewritten}
    existing = {(a, b): kind for a, b, kind in edges}
    for (task_id, dep), kind in existing.items():
        if task_id in rewritten_ids and kind == "hard" and (task_id, dep) not in wanted:
            await session.execute(
                delete(TaskDependency).where(
                    TaskDependency.task_id == task_id, TaskDependency.depends_on_task_id == dep
                )
            )
    for task_id, dep in wanted:
        if (task_id, dep) in existing:
            if existing[(task_id, dep)] != "hard":
                await session.execute(
                    update(TaskDependency)
                    .where(
                        TaskDependency.task_id == task_id,
                        TaskDependency.depends_on_task_id == dep,
                    )
                    .values(kind="hard")
                )
            continue
        session.add(
            TaskDependency(
                organization_id=run.organization_id,
                project_id=run.project_id,
                run_id=run.id,
                task_id=task_id,
                depends_on_task_id=dep,
                kind="hard",
            )
        )
    for key, task in by_key.items():
        if TaskStatus(task.status) not in TERMINAL_TASK:
            task.critical_path = checked.critical_path.get(key, task.critical_path)

    run.plan_version += 1
    run.plan = _snapshot(run.plan or {}, checked, run.plan_version)
    await session.flush()
    for planned in report.add:
        task = by_key[planned.key]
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
                "cause": "replan",
            },
        )
    await _artifact(session, run, report.diff(), round_no)
    await emit_run(
        session,
        run,
        "run.replanned",
        plan_version=run.plan_version,
        round=round_no,
        added=[t.key for t in report.add],
        modified=[c.key for c in report.modify],
        removed=list(report.remove),
        reopened=[*checked.reopened, *checked.unblocked],
    )


async def _reopen(session: AsyncSession, task: ExecutionTask, reason: str) -> None:
    """Back to ``pending`` outside the normal transitions, like the manual retry (13 §2.11)."""
    old = task.status
    if old == T.PENDING.value:
        return
    task.status = T.PENDING.value
    task.blocked_reason = None
    task.retry_at = None
    task.completed_at = None
    await emit_task(session, task, old, T.PENDING.value, reason)


def _snapshot(plan: dict[str, Any], checked: CheckedReplan, version: int) -> dict[str, Any]:
    """The plan document after the re-plan: its planned tasks (follow-up and debugging tasks
    stay out, as at planning time), their edges, the checkpoints and a note."""
    report = checked.report
    removed = set(report.remove)
    changes = {c.key: c for c in report.modify}
    tasks = []
    for entry in plan.get("tasks", []):
        key = entry.get("key")
        if key in removed:
            continue
        if key in changes:
            change = changes[key]
            entry = {**entry, **change.changes()}
            entry["depends_on"] = [
                e.depends_on for e in checked.edges if e.task == key and e.kind == "hard"
            ]
        tasks.append(entry)
    tasks += [t.model_dump(mode="json", exclude_none=True) for t in report.add]
    planned = [t["key"] for t in tasks]
    edges = [
        {"from": e.depends_on, "to": e.task, "kind": e.kind}
        for e in checked.edges
        if e.task in planned and e.depends_on in planned
    ]
    has_dependents = {e["from"] for e in edges}
    checkpoints = []
    for checkpoint in plan.get("checkpoints", []):
        after = [k for k in checkpoint.get("after", []) if k not in removed]
        if checkpoint.get("name") == "final":  # V8: the final checkpoint follows every leaf
            after = list(dict.fromkeys([*after, *(k for k in planned if k not in has_dependents)]))
        checkpoints.append({**checkpoint, "after": after})
    notes = [*plan.get("notes", []), f"re-plan v{version}: {report.summary[:300]}"]
    return {**plan, "version": version, "tasks": tasks, "edges": edges, "checkpoints": checkpoints,
            "notes": notes}  # fmt: skip


async def _artifact(
    session: AsyncSession, run: ExecutionRun, diff: dict[str, Any], round_no: int
) -> None:
    body = json.dumps(diff, sort_keys=True)
    data = body.encode("utf-8")
    await session.execute(
        text(
            "INSERT INTO task_artifacts (id, organization_id, project_id, run_id, type, name, "
            "media_type, revision, inline_content, size_bytes, sha256, metadata) VALUES (:id, "
            ":org, :project, :run, 'replan_diff', :name, 'application/json', :rev, :body, :size, "
            ":sha, CAST(:meta AS jsonb))"
        ),
        {
            "id": uuid7(),
            "org": run.organization_id,
            "project": run.project_id,
            "run": run.id,
            "name": f"replan-v{run.plan_version}.json",
            "rev": run.plan_version,
            "body": body[:65536],
            "size": len(data),
            "sha": hashlib.sha256(data).digest(),
            "meta": json.dumps({"round": round_no, "plan_version": run.plan_version}),
        },
    )
