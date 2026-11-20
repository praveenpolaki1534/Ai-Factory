"""Change requests and merge conflicts resolved by follow-up tasks (04 §9.3, 08 §A15.3).

**Change requests.** An agent that must change files another task owns calls
``task.request_change``; the attempt ends and :func:`request_change`:

- validates the paths (workspace-relative, never ``.git``, ``.ai-factory`` or secret files);
- finds each path's owner in the run: the task whose owned globs cover it (the planner's tasks
  first, then the most specific glob), not the requester and not a failed/blocked/cancelled/
  skipped task;
- inserts one follow-up per owner (``inserted_cause = change_request``) in the owner's role with
  the request, owning exactly the requested paths and depending on the owner, so it runs after
  the owner finished its own work (a running owner is not interrupted: no turn-boundary notice in
  v0). An owner that itself depends on the requester is not waited for (that would deadlock);
  the owner later builds on the changed file. Paths nobody can take go to an ``integrator``
  follow-up;
- records the request in the requester's ``spec.change_requests``; the requester waits
  (``change_request``).

**Merge conflicts.** When an attempt's merge into the run branch conflicts, :func:`open_conflict`
inserts a ``conflict_resolution`` task for the ``integrator`` with the attempt's diff and the
conflicting paths, owning the task's paths plus those paths and running the task's gates. The
task waits (``change_request``). A merge that would leave the migrations with two Alembic heads
(two tasks each added one on the same parent) is undone and resolved the same way.

**Resolution** (:func:`advance`, every tick): when all of a waiting task's follow-ups completed,
a change request gives the task a new attempt that is not counted (``max_attempts`` + 1); a
conflict completes the task with the resolution's merge commit and records its execution
summary. A follow-up that fails, blocks or is cancelled blocks the waiting task. A task makes at
most three change requests.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.context import writers
from aifp.core.ids import uuid7
from aifp.events import service as events
from aifp.orchestrator.models import ExecutionRun, ExecutionTask, TaskDependency
from aifp.orchestrator.service import set_task_status, wake
from aifp.orchestrator.states import TaskStatus as T
from aifp.workspace.paths import (
    PathPolicyError,
    check_relative,
    covered,
    glob_matches,
    in_git_dir,
    is_protected,
)

MAX_CHANGE_REQUESTS = 3
FOLLOW_UP_PRIORITY = 85
DIFF_CHARS = 6000
UNUSABLE = frozenset({T.FAILED.value, T.BLOCKED.value, T.CANCELLED.value, T.SKIPPED.value})


class ChangeRequestError(ValueError):
    """The request cannot be acted on; the message is shown to the agent's next attempt."""


def _paths(raw: Sequence[Any]) -> list[str]:
    paths: set[str] = set()
    for item in raw:
        try:
            path = check_relative(str(item))
        except PathPolicyError:
            continue
        if not in_git_dir(path) and not is_protected(path):
            paths.add(path)
    return sorted(paths)


def _owner(
    path: str, tasks: Sequence[ExecutionTask], requester: ExecutionTask
) -> ExecutionTask | None:
    candidates = [
        t
        for t in tasks
        if t.id != requester.id and t.status not in UNUSABLE and covered(path, list(t.owned_paths))
    ]

    def rank(t: ExecutionTask) -> tuple[bool, int, str]:
        specific = max((len(g) for g in t.owned_paths if glob_matches(g, path)), default=0)
        return (t.inserted_cause != "plan", -specific, t.task_key)

    return min(candidates, key=rank, default=None)


def _seq(tasks: Sequence[ExecutionTask]) -> int:
    return 150_000 + len(tasks)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n[truncated]"


async def _insert(
    session: AsyncSession, run: ExecutionRun, task: ExecutionTask, cause: str, upstream: UUID | None
) -> None:
    session.add(task)
    await session.flush()
    if upstream is not None:
        session.add(
            TaskDependency(
                organization_id=run.organization_id,
                project_id=run.project_id,
                run_id=run.id,
                task_id=task.id,
                depends_on_task_id=upstream,
                kind="hard",
            )
        )
        await session.flush()
    await events.emit(
        session,
        organization_id=run.organization_id,
        project_id=run.project_id,
        run_id=run.id,
        task_id=task.id,
        type="task.created",
        data={"task_id": str(task.id), "key": task.task_key, "role": task.role, "cause": cause},
    )


async def _run_tasks(session: AsyncSession, run: ExecutionRun) -> list[ExecutionTask]:
    return list(await session.scalars(select(ExecutionTask).where(ExecutionTask.run_id == run.id)))


async def _downstream(session: AsyncSession, run: ExecutionRun, task_id: UUID) -> set[UUID]:
    """Every task that depends on ``task_id``, directly or transitively."""
    edges = await session.execute(
        select(TaskDependency.task_id, TaskDependency.depends_on_task_id).where(
            TaskDependency.run_id == run.id
        )
    )
    dependents: dict[UUID, list[UUID]] = {}
    for task, upstream in edges:
        dependents.setdefault(upstream, []).append(task)
    found: set[UUID] = set()
    frontier = [task_id]
    while frontier:
        for dependent in dependents.get(frontier.pop(), []):
            if dependent not in found:
                found.add(dependent)
                frontier.append(dependent)
    return found


async def request_change(
    session: AsyncSession,
    run: ExecutionRun,
    requester: ExecutionTask,
    request: Mapping[str, Any],
) -> list[ExecutionTask]:
    history = list((requester.spec or {}).get("change_requests") or [])
    if sum(1 for h in history if h.get("kind") == "change") >= MAX_CHANGE_REQUESTS:
        msg = f"this task already made {MAX_CHANGE_REQUESTS} change requests"
        raise ChangeRequestError(msg)
    paths = _paths(request.get("target_paths") or [])
    if not paths:
        msg = "none of the requested paths can be changed by another task"
        raise ChangeRequestError(msg)
    tasks = await _run_tasks(session, run)
    groups: dict[UUID | None, list[str]] = {}
    owners: dict[UUID | None, ExecutionTask | None] = {}
    for path in paths:
        owner = _owner(path, tasks, requester)
        key = owner.id if owner is not None else None
        groups.setdefault(key, []).append(path)
        owners[key] = owner
    reason = " ".join(str(request.get("reason", "")).split())[:2000]
    proposed = str(request.get("proposed_change", ""))[:8000]
    number = len(history) + 1
    # An owner that (transitively) waits for the requester must not be waited for in turn: that
    # would be a cycle. Its follow-up runs now, and the owner later builds on the changed file.
    downstream = await _downstream(session, run, requester.id)
    created: list[ExecutionTask] = []
    for index, (key, group) in enumerate(sorted(groups.items(), key=lambda kv: kv[1][0])):
        owner = owners[key]
        upstream = key if key is not None and key not in downstream else None
        suffix = f"-{index + 1}" if len(groups) > 1 else ""
        goal = "\n".join(
            [
                f"Task '{requester.task_key}' ({requester.title}, role {requester.role}) needs "
                "these files changed, and they are yours to change:",
                *(f"- {p}" for p in group),
                "",
                f"Reason: {reason}",
                "",
                "Proposed change:",
                proposed,
                "",
                "Make the change so it fits the rest of the module, keep existing behaviour "
                "unless the request says otherwise, and report what you changed.",
            ]
        )
        follow = ExecutionTask(
            id=uuid7(),
            organization_id=run.organization_id,
            project_id=run.project_id,
            run_id=run.id,
            task_key=f"cr-{requester.task_key}-{number}{suffix}"[:121],
            role=owner.role if owner is not None else "integrator",
            task_type=owner.task_type if owner is not None else "integrate",
            inserted_cause="change_request",
            title=f"Change {group[0]}{f' (+{len(group) - 1})' if len(group) > 1 else ''} "
            f"for {requester.task_key}"[:160],
            spec={
                "goal": goal[:8000],
                "seq": _seq(tasks) + index,
                "change_request": {"from_task": requester.task_key, "paths": group},
            },
            requirement_keys=list(requester.requirement_keys),
            owned_paths=group,
            read_paths=[],
            gates=list(owner.gates) if owner is not None else [],
            priority=max(FOLLOW_UP_PRIORITY, requester.priority),
            critical_path=requester.critical_path + 1,
            is_mandatory=True,
            status=T.PENDING.value,
        )
        await _insert(session, run, follow, "change_request", upstream)
        created.append(follow)
    entry = {
        "kind": "change",
        "paths": paths,
        "reason": reason,
        "follow_ups": [t.task_key for t in created],
        "owners": sorted({o.task_key for o in owners.values() if o is not None}),
        "status": "open",
    }
    requester.spec = {**(requester.spec or {}), "change_requests": [*history, entry]}
    return created


async def open_conflict(
    session: AsyncSession,
    run: ExecutionRun,
    task: ExecutionTask,
    *,
    conflicts: Sequence[str],
    diff: str,
    attempt_commit: str,
    report: Mapping[str, Any],
    reason: str | None = None,
) -> ExecutionTask:
    """The resolution task of a conflicting merge. ``reason`` is set when no text conflicted
    but the merge broke the migrations' revision graph (:mod:`aifp.workspace.alembic`): the
    resolution then re-parents the task's migration onto the run branch's latest one."""
    history = list((task.spec or {}).get("change_requests") or [])
    tasks = await _run_tasks(session, run)
    if reason:
        problem = [
            f"Task '{task.task_key}' ({task.title}, role {task.role}) finished, but merging it "
            f"would break the database migrations: {reason}. The files involved:",
            *(f"- {p}" for p in conflicts),
            "",
            "Apply the task's changes on top of the current files, with its migration revising "
            "the run branch's latest migration (its `down_revision`) under a revision id and "
            "file name no other migration uses, so there is one head again. Keep both "
            "migrations' changes, and run nothing destructive.",
        ]
    else:
        problem = [
            f"Task '{task.task_key}' ({task.title}, role {task.role}) finished, but its changes "
            "conflict with what the run branch merged since it started, in:",
            *(f"- {p}" for p in conflicts),
            "",
            "Apply the task's intent on top of the current files: keep both sides' behaviour, "
            "resolve the conflicting parts, and run nothing destructive.",
        ]
    goal = "\n".join(
        [
            *problem,
            f"The task's summary: {' '.join(str(report.get('summary', '')).split())[:1000]}",
            f"Its changes against its base (attempt commit {attempt_commit[:12]}):",
            "```diff",
            _clip(diff, DIFF_CHARS),
            "```",
        ]
    )
    follow = ExecutionTask(
        id=uuid7(),
        organization_id=run.organization_id,
        project_id=run.project_id,
        run_id=run.id,
        task_key=f"resolve-{task.task_key}-a{task.attempt_count}"[:121],
        role="integrator",
        task_type="integrate",
        inserted_cause="conflict_resolution",
        title=f"Resolve the merge conflict of {task.task_key}"[:160],
        spec={
            "goal": goal[:8000],
            "seq": _seq(tasks),
            "conflict": {"task": task.task_key, "paths": list(conflicts)}
            | ({"reason": reason} if reason else {}),
        },
        requirement_keys=list(task.requirement_keys),
        owned_paths=sorted({*task.owned_paths, *conflicts}),
        read_paths=[],
        gates=list(task.gates),
        priority=max(FOLLOW_UP_PRIORITY, task.priority),
        critical_path=task.critical_path + 1,
        is_mandatory=True,
        status=T.PENDING.value,
    )
    await _insert(session, run, follow, "conflict_resolution", None)
    entry = {
        "kind": "conflict",
        "paths": list(conflicts),
        "follow_ups": [follow.task_key],
        "attempt_commit": attempt_commit,
        "report": dict(report),
        "status": "open",
    }
    task.spec = {**(task.spec or {}), "change_requests": [*history, entry]}
    return follow


async def advance(
    session: AsyncSession, run: ExecutionRun, tasks: Sequence[ExecutionTask], now: datetime
) -> bool:
    """Resume, complete or block tasks waiting on follow-ups; returns whether any changed."""
    by_key = {t.task_key: t for t in tasks}
    changed = False
    for task in tasks:
        if task.status != T.WAITING.value or task.wait_reason != "change_request":
            continue
        history = list((task.spec or {}).get("change_requests") or [])
        if not history or history[-1].get("status") != "open":
            continue
        entry = dict(history[-1])
        follow_ups = [by_key.get(k) for k in entry.get("follow_ups", [])]
        bad = next((f for f in follow_ups if f is None or f.status in UNUSABLE), None)
        done = all(f is not None and f.status == T.COMPLETED.value for f in follow_ups)
        if bad is None and not done:
            continue
        if bad is not None:
            entry["status"] = "failed"
            await set_task_status(
                session,
                task,
                T.BLOCKED,
                reason=f"follow_up_{bad.status}:{bad.task_key}",
                now=now,
            )
        elif entry.get("kind") == "conflict":
            entry["status"] = "merged"
            resolution = follow_ups[-1]
            assert resolution is not None
            task.merged_commit = resolution.merged_commit
            task.result = entry.get("report")
            await set_task_status(session, task, T.COMPLETED, now=now)
            await writers.record_completion(
                session,
                organization_id=run.organization_id,
                project_id=run.project_id,
                facts=writers.TaskFacts(
                    task_id=task.id,
                    task_key=task.task_key,
                    title=task.title,
                    role=task.role,
                    run_no=run.run_no,
                    merged_commit=task.merged_commit,
                    gates_passed=tuple(resolution.gates),
                ),
                report=entry.get("report") or {},
            )
        else:
            entry["status"] = "merged"
            if task.max_attempts < 10:
                task.max_attempts += 1  # 04 §9.3: the attempt that asked is not counted
            await set_task_status(session, task, T.READY, now=now)
        task.spec = {**task.spec, "change_requests": [*history[:-1], entry]}
        changed = True
    if changed:
        await wake(session, run.id)
    return changed
