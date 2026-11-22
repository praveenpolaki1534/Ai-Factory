"""Run and task state machines (08 §A2, §A3).

The database only constrains values (05 §4.4); every transition goes through
:func:`check_run_transition` / :func:`check_task_transition` first. ``running → ready`` exists for
``pause_now`` (the attempt is cancelled and not counted, 08 §A11). ``failed``/``blocked → ready``
is not a normal transition: only the manual task retry reopens a task (:data:`REOPENABLE`).
Likewise only a maintainer's skip (13 §2.11) ends a task that is not running as ``skipped``
(:data:`SKIPPABLE`).
"""

from __future__ import annotations

from enum import StrEnum


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    WAITING_APPROVAL = "waiting_approval"
    BUDGET_EXHAUSTED = "budget_exhausted"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    WAITING = "waiting"
    RETRYING = "retrying"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


R, T = RunStatus, TaskStatus
ACTIVE_RUN = frozenset({R.QUEUED, R.RUNNING})
SUSPENDED_RUN = frozenset({R.PAUSED, R.WAITING_APPROVAL, R.BUDGET_EXHAUSTED})
TERMINAL_RUN = frozenset({R.COMPLETED, R.FAILED, R.CANCELLED})
NON_TERMINAL_RUN = ACTIVE_RUN | SUSPENDED_RUN

TERMINAL_TASK = frozenset({T.COMPLETED, T.FAILED, T.BLOCKED, T.CANCELLED, T.SKIPPED})
# Tasks that are not done and not waiting on a dependency.
IN_FLIGHT_TASK = frozenset({T.READY, T.RUNNING, T.RETRYING, T.WAITING})
# A hard dependency in one of these states blocks its dependents (08 §A3 propagation).
FAILED_TASK = frozenset({T.FAILED, T.BLOCKED, T.CANCELLED})
SATISFIED_TASK = frozenset({T.COMPLETED, T.SKIPPED})
REOPENABLE = frozenset({T.FAILED, T.BLOCKED})
SKIPPABLE = frozenset({T.PENDING, T.READY, T.RETRYING, T.WAITING, T.FAILED, T.BLOCKED})

RUN_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    R.QUEUED: frozenset({R.RUNNING, R.CANCELLED}),
    R.RUNNING: frozenset(
        {R.WAITING_APPROVAL, R.PAUSED, R.BUDGET_EXHAUSTED, R.COMPLETED, R.FAILED, R.CANCELLED}
    ),
    R.WAITING_APPROVAL: frozenset({R.RUNNING, R.CANCELLED, R.BUDGET_EXHAUSTED}),
    R.PAUSED: frozenset({R.RUNNING, R.CANCELLED}),
    R.BUDGET_EXHAUSTED: frozenset({R.RUNNING, R.CANCELLED}),
    R.COMPLETED: frozenset(),
    R.FAILED: frozenset(),
    R.CANCELLED: frozenset(),
}

TASK_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    T.PENDING: frozenset({T.READY, T.SKIPPED, T.BLOCKED, T.CANCELLED}),
    T.READY: frozenset({T.RUNNING, T.CANCELLED}),
    T.RUNNING: frozenset(
        {T.COMPLETED, T.RETRYING, T.WAITING, T.FAILED, T.BLOCKED, T.CANCELLED, T.READY}
    ),
    T.RETRYING: frozenset({T.READY, T.CANCELLED}),
    # → completed: the task's merge conflict was resolved and merged by its follow-up (08 §A15.3).
    # → failed: the approval its change needed was rejected or expired (orchestrator.approvals).
    T.WAITING: frozenset({T.READY, T.BLOCKED, T.CANCELLED, T.COMPLETED, T.FAILED}),
    T.COMPLETED: frozenset(),
    T.FAILED: frozenset(),
    T.BLOCKED: frozenset(),
    T.CANCELLED: frozenset(),
    T.SKIPPED: frozenset(),
}


class InvalidTransitionError(Exception):
    def __init__(self, entity: str, old: str, new: str) -> None:
        super().__init__(f"{entity} cannot go from {old} to {new}")
        self.entity = entity
        self.old = old
        self.new = new


def check_run_transition(old: RunStatus | str, new: RunStatus | str) -> None:
    if RunStatus(new) not in RUN_TRANSITIONS[RunStatus(old)]:
        raise InvalidTransitionError("run", str(old), str(new))


def check_task_transition(old: TaskStatus | str, new: TaskStatus | str) -> None:
    if TaskStatus(new) not in TASK_TRANSITIONS[TaskStatus(old)]:
        raise InvalidTransitionError("task", str(old), str(new))
