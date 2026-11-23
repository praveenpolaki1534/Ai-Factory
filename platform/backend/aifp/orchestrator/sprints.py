"""A phase built sprint by sprint (:mod:`aifp.requirements.sprints` plans the sprints).

After the planner's graph is validated, each task gets the sprint it belongs to, without a model:

- a task that builds features (their ``REQ-`` keys in its ``requirements``) belongs to the latest
  sprint of those features, and a task belongs to no earlier sprint than any task it depends on,
  so a review, a migration or the integration after a sprint's code lands in that sprint or later;
- a task with neither (requirements analysis, architecture and database design, the starter kit
  and the dependencies) is the **foundation**, sprint 0.

A sprint is a grouping, not a barrier: a task of sprint ``n + 1`` waits only for its own
dependencies and the plan's ``order`` edges between tasks whose owned paths overlap
(:func:`aifp.orchestrator.plan.validate`), so the agents keep working while sprint ``n`` ends
(a full barrier left half of them idle: every first task of a sprint waited for every last task,
reviews included, of the one before; file leases still keep two tasks off the same files). Each
sprint but the last ends at a checkpoint, ``sprint-<n>``, with the gates of
:data:`SPRINT_GATES`, due once that sprint's own tasks are done: the sprint's code is compiled,
tested and started, and its stories walked through in a browser (a tag and an integration
version when it passes), and its failures are debugged while they are still small. The last
sprint ends at the run's ``final`` checkpoint.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.orchestrator.plan import Checkpoint, ValidatedPlan

FOUNDATION = 0
# A sprint's stories are checked in a browser too (aifp.gates.e2e): a sprint without end-to-end
# tests gets a warning, never a failure.
SPRINT_GATES = ("compile", "unit_tests", "backend_start", "e2e_tests")


def checkpoint_name(sprint: int) -> str:
    return f"sprint-{sprint}"


def task_sprints(plan: ValidatedPlan, sprint_of_key: Mapping[str, int]) -> dict[str, int]:
    """Each task's sprint (see the module's docstring)."""
    by_key = {t.key: t for t in plan.tasks}
    waits: dict[str, list[str]] = {t.key: [] for t in plan.tasks}
    for edge in plan.edges:
        if edge.task in waits and edge.depends_on in by_key:
            waits[edge.task].append(edge.depends_on)
    for task in plan.tasks:
        waits[task.key] += [d for d in task.depends_on if d in by_key]
    sprint: dict[str, int] = {}

    def visit(key: str, path: frozenset[str]) -> int:
        if key in sprint:
            return sprint[key]
        own = [sprint_of_key[r] for r in by_key[key].requirements if r in sprint_of_key]
        inherited = [visit(d, path | {key}) for d in waits[key] if d not in path]
        sprint[key] = max([*own, *inherited], default=FOUNDATION)
        return sprint[key]

    for task in plan.tasks:
        visit(task.key, frozenset())
    return sprint


def with_sprints(plan: ValidatedPlan, sprint_of_key: Mapping[str, int]) -> ValidatedPlan:
    """The plan with each task's sprint and a checkpoint after each sprint but the last; no edges
    are added between sprints. A release of one sprint only gets its tasks' sprints."""
    if not sprint_of_key:
        return plan
    sprint = task_sprints(plan, sprint_of_key)
    built = len({n for n in sprint.values() if n != FOUNDATION})
    return _apply(
        plan,
        sprint,
        f"Sprints: {built} sprint(s) of the release's features, each checked at its own "
        "checkpoint; a sprint does not wait for the one before",
    )


def _apply(plan: ValidatedPlan, sprint: Mapping[str, int], note: str) -> ValidatedPlan:
    tasks = tuple(t.model_copy(update={"sprint": sprint[t.key]}) for t in plan.tasks)
    numbers = sorted(set(sprint.values()))
    members = {n: [t.key for t in plan.tasks if sprint[t.key] == n] for n in numbers}
    checkpoints = list(plan.checkpoints)
    built = [n for n in numbers if n != FOUNDATION]
    for n in built[:-1]:
        name = checkpoint_name(n)
        own = next((i for i, c in enumerate(checkpoints) if c.name == name), None)
        if own is None:
            checkpoints.append(Checkpoint(name=name, after=tuple(members[n]), gates=SPRINT_GATES))
            continue
        # The planner, told about the sprints, may name its own checkpoint after one, without
        # gates: a gate-less checkpoint validates nothing, so the sprint's gates and tasks join it.
        theirs = checkpoints[own]
        checkpoints[own] = Checkpoint(
            name=name,
            after=tuple(dict.fromkeys([*theirs.after, *members[n]])),
            gates=tuple(dict.fromkeys([*theirs.gates, *SPRINT_GATES])),
        )
    notes = [*plan.notes, note] if built else list(plan.notes)
    return ValidatedPlan(
        tasks=tasks,
        edges=plan.edges,
        checkpoints=tuple(checkpoints),
        critical_path=plan.critical_path,
        notes=tuple(notes),
    )


# --- a feature built in sprints (17 §5.1 step 5) ------------------------------------------------

# The layer each kind of task belongs to: what the data and the API need first, then the screens
# on them, then the tests of both. Everything else (the impact analysis, reviews, debugging) has
# no layer of its own and goes with what it depends on.
FEATURE_LAYERS: dict[str, int] = {
    "design_database": 1,
    "implement_db_migration": 1,
    "implement_backend": 1,
    "integrate": 1,
    "design_ui": 2,
    "implement_frontend": 2,
    "generate_tests": 3,
    "security_review": 3,
    "generate_docs": 3,
}
LAYER_NAMES = {1: "Data and APIs", 2: "Screens", 3: "Tests and review"}


def feature_sprints(plan: ValidatedPlan) -> dict[str, int]:
    """Each task's sprint in a feature built in layers, numbered from 1 with no gaps; empty when
    the feature has fewer than two layers (one sprint is just the run)."""
    layered = _layers(plan)
    used = sorted({n for n in layered.values() if n != FOUNDATION})
    if len(used) < 2:
        return {}
    number = {layer: i for i, layer in enumerate(used, start=1)}
    return {k: number.get(v, FOUNDATION) for k, v in layered.items()}


def _layers(plan: ValidatedPlan) -> dict[str, int]:
    by_key = {t.key: t for t in plan.tasks}
    waits: dict[str, list[str]] = {t.key: [d for d in t.depends_on if d in by_key]
                                   for t in plan.tasks}  # fmt: skip
    for edge in plan.edges:
        if edge.task in waits and edge.depends_on in by_key:
            waits[edge.task].append(edge.depends_on)
    layer: dict[str, int] = {}

    def visit(key: str, path: frozenset[str]) -> int:
        if key not in layer:
            own = FEATURE_LAYERS.get(by_key[key].task_type, FOUNDATION)
            inherited = [visit(d, path | {key}) for d in waits[key] if d not in path]
            layer[key] = max([own, *inherited])
        return layer[key]

    for task in plan.tasks:
        visit(task.key, frozenset())
    return layer


def sprint_names(plan: ValidatedPlan | Mapping[str, Any]) -> dict[int, str]:
    """What each sprint of a feature built in layers holds, named by its highest layer."""
    tasks = plan.get("tasks", []) if isinstance(plan, Mapping) else [
        t.model_dump() for t in plan.tasks
    ]  # fmt: skip
    found: dict[int, int] = {}
    for task in tasks:
        n = task.get("sprint")
        if isinstance(n, int) and n != FOUNDATION:
            found[n] = max(found.get(n, 0), FEATURE_LAYERS.get(str(task.get("task_type")), 0))
    return {n: LAYER_NAMES.get(layer, f"Sprint {n}") for n, layer in sorted(found.items())}


def with_feature_sprints(plan: ValidatedPlan) -> ValidatedPlan:
    """A feature of two or more layers built in sprints: data and APIs, screens, tests and
    review, each but the last checked at its own checkpoint (a sprint does not wait for the one
    before, as for a release)."""
    sprint = feature_sprints(plan)
    if not sprint:
        return plan
    layers: dict[int, int] = {}
    for task in plan.tasks:
        n = sprint[task.key]
        if n != FOUNDATION:
            layers[n] = max(layers.get(n, 0), FEATURE_LAYERS.get(task.task_type, 0))
    named = "; ".join(
        f"{n} {LAYER_NAMES.get(layer, '')}".strip() for n, layer in sorted(layers.items())
    )
    return _apply(
        plan, sprint, f"Sprints: {named}, each but the last checked at its own checkpoint"
    )


def sprint_of_task(spec: Mapping[str, Any] | None) -> int | None:
    """The sprint a stored task belongs to (``execution_tasks.spec["sprint"]``), if planned so."""
    value = (spec or {}).get("sprint")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# --- a release's build, read back by sprint -----------------------------------------------------


@dataclass(frozen=True, slots=True)
class SprintTask:
    id: UUID
    key: str
    title: str
    role: str
    task_type: str
    status: str
    sprint: int | None
    requirement_keys: list[str]


@dataclass(frozen=True, slots=True)
class ReleaseRun:
    id: UUID
    run_no: int
    status: str
    checkpoints: dict[str, str]  # checkpoint name -> its state (pending, running, passed...)
    tasks: list[SprintTask]


async def release_run(session: AsyncSession, project_id: UUID, release: int) -> ReleaseRun | None:
    """The latest build of ``release`` with its tasks; None before one starts."""
    row = (
        await session.execute(
            text(
                "SELECT id, run_no, status, summary -> 'checkpoints' FROM execution_runs "
                "WHERE project_id = :p AND kind = 'build' "
                "AND jsonb_typeof(params -> 'release') = 'number' "
                "AND (params ->> 'release')::int = :r ORDER BY run_no DESC LIMIT 1"
            ),
            {"p": project_id, "r": release},
        )
    ).first()
    if row is None:
        return None
    tasks = [
        SprintTask(
            id=t.id,
            key=t.task_key,
            title=t.title,
            role=t.role,
            task_type=t.task_type,
            status=t.status,
            sprint=sprint_of_task(t.spec),
            requirement_keys=list(t.requirement_keys or []),
        )
        for t in await session.execute(
            text(
                "SELECT id, task_key, title, role, task_type, status, spec, requirement_keys "
                "FROM execution_tasks WHERE run_id = :r ORDER BY created_at, task_key"
            ),
            {"r": row[0]},
        )
    ]
    states = row[3] if isinstance(row[3], dict) else {}
    return ReleaseRun(
        id=row[0],
        run_no=row[1],
        status=row[2],
        checkpoints={
            str(name): str((state or {}).get("status") or "pending")
            for name, state in states.items()
            if isinstance(state, dict)
        },
        tasks=tasks,
    )
