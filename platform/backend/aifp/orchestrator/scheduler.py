"""The scheduling decision for one orchestrator tick, as a pure function (08 §A3, §A5, §A6.3, §A13).

:func:`decide` takes a snapshot of one run (tasks, edges, the project's active file leases, free
slots, the clock) and returns the transitions to apply. The database tick applies them; the
property tests run the same function against random graphs.

Readiness, per incoming edge (08 §A5):

- ``hard``: satisfied by ``completed``/``skipped``; ``failed``/``blocked``/``cancelled`` blocks
  the dependent (``dependency_<status>:<key>``), transitively;
- ``order``: satisfied once the predecessor is terminal in any state (failure does not block);
- ``on_failure``: satisfied only by ``failed``/``blocked``; any other terminal state skips the
  dependent (``predecessor_<status>:<key>``).

A pending task with all edges satisfied evaluates its condition (A13): true → ``ready``,
false → ``skipped``. Dispatch takes ready tasks by critical path, then priority, then creation
order, within the free slots, skipping tasks whose owned paths intersect an active lease and tasks
the tick holds back (``held_back``: their role used its tokens, 07 §7.2); they stay ready for the
next tick. ``retrying`` tasks whose ``retry_at`` has passed become ``ready``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from aifp.orchestrator.globs import any_intersect
from aifp.orchestrator.states import (
    FAILED_TASK,
    IN_FLIGHT_TASK,
    SATISFIED_TASK,
    TERMINAL_TASK,
    TaskStatus,
)

T = TaskStatus
EdgeKind = Literal["hard", "order", "on_failure"]


@dataclass(frozen=True, slots=True)
class TaskNode:
    id: UUID
    key: str
    status: TaskStatus
    priority: int = 50
    critical_path: int = 0
    seq: int = 0  # creation order, the last tie-breaker
    owned_paths: tuple[str, ...] = ()
    condition: Mapping[str, Any] | None = None
    retry_at: datetime | None = None
    is_mandatory: bool = True


@dataclass(frozen=True, slots=True)
class DepEdge:
    task_id: UUID
    depends_on: UUID
    kind: EdgeKind = "hard"


@dataclass(frozen=True, slots=True)
class ConditionContext:
    """What A13 conditions can test. Unknown condition keys evaluate to false (fail closed)."""

    mode: str = "build"
    failed_gates: frozenset[tuple[str, str]] = frozenset()  # (task key or checkpoint, gate type)
    artifacts: frozenset[str] = frozenset()
    stack_capabilities: frozenset[str] = frozenset()
    requirements_in_scope: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Snapshot:
    tasks: Mapping[UUID, TaskNode]
    edges: tuple[DepEdge, ...]
    now: datetime
    free_slots: int
    active_leases: tuple[tuple[UUID, str], ...] = ()  # (holder task id, glob) in the project
    dispatch_allowed: bool = True
    conditions: ConditionContext = field(default_factory=ConditionContext)
    held_back: frozenset[UUID] = frozenset()  # ready tasks that may not start (a role's tokens)


@dataclass(frozen=True, slots=True)
class Change:
    task_id: UUID
    old: TaskStatus
    new: TaskStatus
    reason: str | None = None


RunOutcome = Literal["continue", "completed", "failed", "stuck"]


@dataclass(frozen=True, slots=True)
class Decision:
    changes: tuple[Change, ...]
    dispatch: tuple[UUID, ...]
    outcome: RunOutcome
    statuses: Mapping[UUID, TaskStatus]  # after applying the changes


def evaluate_condition(condition: Mapping[str, Any] | None, ctx: ConditionContext) -> bool:
    if not condition:
        return True
    if len(condition) != 1:
        return all(evaluate_condition({k: v}, ctx) for k, v in condition.items())
    [(name, value)] = condition.items()
    if name == "all" and isinstance(value, list):
        return all(evaluate_condition(c, ctx) for c in value if isinstance(c, Mapping))
    if name == "any" and isinstance(value, list):
        return any(evaluate_condition(c, ctx) for c in value if isinstance(c, Mapping))
    if name == "on_gate_failed" and isinstance(value, Mapping):
        return (str(value.get("task")), str(value.get("gate"))) in ctx.failed_gates
    if name == "on_mode" and isinstance(value, list):
        return ctx.mode in value
    if name == "if_stack_has":
        return str(value) in ctx.stack_capabilities
    if name == "if_requirement_in_scope":
        return str(value) in ctx.requirements_in_scope
    if name == "if_artifact":
        return str(value) in ctx.artifacts
    return False


def _topological(tasks: Mapping[UUID, TaskNode], incoming: dict[UUID, list[DepEdge]]) -> list[UUID]:
    """Dependencies before dependents; ties by creation order (the graph is validated acyclic)."""
    order: list[UUID] = []
    state: dict[UUID, int] = {}
    for start in sorted(tasks, key=lambda t: tasks[t].seq):
        stack: list[tuple[UUID, bool]] = [(start, False)]
        while stack:
            node, done = stack.pop()
            if done:
                state[node] = 2
                order.append(node)
                continue
            if state.get(node):
                continue
            state[node] = 1
            stack.append((node, True))
            deps = sorted(
                (e.depends_on for e in incoming.get(node, ()) if e.depends_on in tasks),
                key=lambda d: tasks[d].seq,
                reverse=True,
            )
            stack.extend((dep, False) for dep in deps if not state.get(dep))
    return order


def _resolve(
    node: TaskNode,
    edges: list[DepEdge],
    status: Mapping[UUID, TaskStatus],
    tasks: Mapping[UUID, TaskNode],
) -> tuple[TaskStatus | None, str | None]:
    """The new status of a pending task, or (None, None) while it must keep waiting."""
    blocked: str | None = None
    skipped: str | None = None
    waiting = False
    for edge in edges:
        dep = status.get(edge.depends_on)
        if dep is None:  # a dependency outside the snapshot is treated as unmet
            waiting = True
            continue
        key = tasks[edge.depends_on].key
        if edge.kind == "hard":
            if dep in FAILED_TASK:
                blocked = blocked or f"dependency_{dep.value}:{key}"
            elif dep not in SATISFIED_TASK:
                waiting = True
        elif edge.kind == "order":
            if dep not in TERMINAL_TASK:
                waiting = True
        elif dep in TERMINAL_TASK:  # on_failure
            if dep not in {T.FAILED, T.BLOCKED}:
                skipped = skipped or f"predecessor_{dep.value}:{key}"
        else:
            waiting = True
    if blocked:
        return T.BLOCKED, blocked
    if waiting:
        return None, None
    if skipped:
        return T.SKIPPED, skipped
    return T.READY, None


def decide(snapshot: Snapshot) -> Decision:
    tasks = snapshot.tasks
    status: dict[UUID, TaskStatus] = {tid: node.status for tid, node in tasks.items()}
    changes: list[Change] = []

    def move(task_id: UUID, new: TaskStatus, reason: str | None = None) -> None:
        changes.append(Change(task_id, status[task_id], new, reason))
        status[task_id] = new

    for node in sorted(tasks.values(), key=lambda n: n.seq):
        if (
            node.status is T.RETRYING
            and node.retry_at is not None
            and node.retry_at <= snapshot.now
        ):
            move(node.id, T.READY)

    incoming: dict[UUID, list[DepEdge]] = {}
    for edge in snapshot.edges:
        incoming.setdefault(edge.task_id, []).append(edge)
    for task_id in _topological(tasks, incoming):
        if status[task_id] is not T.PENDING:
            continue
        node = tasks[task_id]
        new, reason = _resolve(node, incoming.get(task_id, []), status, tasks)
        if new is T.READY and not evaluate_condition(node.condition, snapshot.conditions):
            new, reason = T.SKIPPED, "condition_false"
        if new is not None:
            move(task_id, new, reason)

    dispatched: list[UUID] = []
    if snapshot.dispatch_allowed and snapshot.free_slots > 0:
        held = list(snapshot.active_leases)
        ready = sorted(
            (tasks[t] for t, s in status.items() if s is T.READY),
            key=lambda n: (-n.critical_path, -n.priority, n.seq),
        )
        for node in ready:
            if len(dispatched) >= snapshot.free_slots:
                break
            if node.id in snapshot.held_back:
                continue  # stays ready until its role's limit is raised (07 §7.2)
            others = [glob for holder, glob in held if holder != node.id]
            if node.owned_paths and any_intersect(node.owned_paths, others):
                continue  # stays ready; the lease frees up when the holder finishes
            move(node.id, T.RUNNING)
            dispatched.append(node.id)
            held.extend((node.id, glob) for glob in node.owned_paths)

    return Decision(
        changes=tuple(changes),
        dispatch=tuple(dispatched),
        outcome=run_outcome(tasks, status),
        statuses=status,
    )


def run_outcome(tasks: Mapping[UUID, TaskNode], status: Mapping[UUID, TaskStatus]) -> RunOutcome:
    """``completed``/``failed`` once every task is terminal; ``stuck`` when nothing can move."""
    if all(s in TERMINAL_TASK for s in status.values()):
        mandatory_ok = all(
            status[t] in SATISFIED_TASK for t, node in tasks.items() if node.is_mandatory
        )
        return "completed" if mandatory_ok else "failed"
    if not any(s in IN_FLIGHT_TASK for s in status.values()):
        return "stuck"
    return "continue"


def fair_shares(limit: int, demands: Mapping[UUID, int], order: Sequence[UUID]) -> dict[UUID, int]:
    """Split an organization's ``limit`` of running tasks between its runs, max-min fair (P8):
    each run gets as many as it wants up to an equal share, and what one does not need goes to
    the others, again in equal shares. Single slots left over go to the runs first in ``order``
    (those with fewer tasks running, then the older ones). One big run used to take every slot
    of the organization while the runs started after it waited."""
    shares = dict.fromkeys(demands, 0)
    left = max(limit, 0)
    wanting = [run for run in order if demands.get(run, 0) > 0]
    while left > 0 and wanting:
        each = left // len(wanting)
        if each == 0:
            for run in wanting[:left]:
                shares[run] += 1
            break
        still: list[UUID] = []
        for run in wanting:
            given = min(each, demands[run] - shares[run])
            shares[run] += given
            left -= given
            if shares[run] < demands[run]:
                still.append(run)
        wanting = still
    return shares
