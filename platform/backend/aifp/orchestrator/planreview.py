"""A review of the plan itself, before any code is written (G-11).

:func:`aifp.orchestrator.plan.validate` says whether a task graph is allowed. :func:`review`
says what a reviewer would ask about an allowed one, without a model:

- **features without tests**: requirement keys the plan builds that no test covers. A feature
  is covered when a task that names it tests it (a ``generate_tests`` task, or an implementation
  task with a test gate or test files of its own, which is how a release is planned), or when a
  ``generate_tests`` task waits for a task that names it;
- **tasks without gates**: tasks that write code and are checked by nothing of their own;
- **untested tasks**: implementation tasks whose owned paths no test task reads, owns or waits
  for, and which bring no tests themselves;
- **the longest chain** of tasks each waiting for the one before: the build cannot finish
  faster than it runs;
- **bottlenecks**: tasks more than :data:`BOTTLENECK_DEPENDENTS` others wait for directly;
- **sprints without a checkpoint**: a sprint that ends at no checkpoint with gates (its own
  ``sprint-<n>``, or the ``final`` one for the last sprint).

The result is kept as ``run.summary["plan_review"]`` and shown in the plan approval. Every list
is capped at :data:`MAX_LISTED`; ``totals`` has the full counts. The failure modes of the
riskiest features are added to it by :mod:`aifp.agents.planreview` (one model call).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from aifp.orchestrator.globs import any_intersect
from aifp.orchestrator.plan import PlannedTask, ValidatedPlan, longest_chain

MAX_LISTED = 25
BOTTLENECK_DEPENDENTS = 5
TEST_GATES = frozenset(
    {"unit_tests", "api_tests", "integration_tests", "e2e_tests", "regression_tests"}
)
# Tasks that build features: the ones a feature's key must be tested through.
FEATURE_TYPES = frozenset(
    {"implement_backend", "implement_frontend", "implement_db_migration", "migrate_module"}
)
# Tasks that write code a gate could check.
CODE_TYPES = FEATURE_TYPES | {"integrate", "generate_tests", "scaffold"}
# Tasks whose code someone should test.
TESTED_TYPES = frozenset({"implement_backend", "implement_frontend", "migrate_module", "integrate"})
# A path segment that starts like this is test code; so is a file name that contains one of
# the infixes.
_TEST_SEGMENTS = ("tests/", "test/", "e2e/", "__tests__/", "test_")
_TEST_INFIXES = (".test.", ".spec.", "_test.")


def is_test_path(glob: str) -> bool:
    """Whether an owned path is test code (``tests/**``, ``*.test.tsx``, ``e2e/**``...)."""
    path = glob.lower()
    return any(path.startswith(s) or f"/{s}" in path for s in _TEST_SEGMENTS) or any(
        infix in path for infix in _TEST_INFIXES
    )


def brings_tests(task: PlannedTask) -> bool:
    """A task that tests what it builds: a test task, a task with a test gate, or one that owns
    test files."""
    return (
        task.task_type == "generate_tests"
        or bool(TEST_GATES & set(task.gates))
        or any(is_test_path(p) for p in task.owned_paths)
    )


def _is_feature_key(key: str) -> bool:
    return not key.startswith("AC-")  # a criterion follows its feature


def features_without_tests(plan: ValidatedPlan, required: Sequence[str] = ()) -> list[str]:
    """The features (requirement keys of implementation tasks, plus ``required``) no test
    covers, in plan order."""
    by_key = {t.key: t for t in plan.tasks}
    features = list(
        dict.fromkeys(
            [
                *required,
                *(
                    key
                    for t in plan.tasks
                    if t.task_type in FEATURE_TYPES
                    for key in t.requirements
                    if _is_feature_key(key)
                ),
            ]
        )
    )
    covered: set[str] = set()
    for task in plan.tasks:
        if not brings_tests(task):
            continue
        covered.update(task.requirements)
        if task.task_type == "generate_tests":
            for dep in task.depends_on:
                if dep in by_key:
                    covered.update(by_key[dep].requirements)
    return [key for key in features if key not in covered]


def tasks_without_gates(plan: ValidatedPlan) -> list[str]:
    """Tasks that write code and list no gate. The platform's own tasks (the starter kit, a
    written document) are checked by the platform and are left out."""
    return [
        t.key
        for t in plan.tasks
        if t.task_type in CODE_TYPES
        and t.owned_paths
        and not t.gates
        and t.kit is None
        and t.document is None
    ]


def untested_tasks(plan: ValidatedPlan) -> list[str]:
    """Implementation tasks nobody tests: they bring no tests, and no test task waits for them
    or reads or owns their paths."""
    testers = [t for t in plan.tasks if t.task_type == "generate_tests"]
    found = []
    for task in plan.tasks:
        if task.task_type not in TESTED_TYPES or not task.owned_paths or brings_tests(task):
            continue
        tested = any(
            task.key in tester.depends_on
            or any_intersect((*tester.read_paths, *tester.owned_paths), task.owned_paths)
            for tester in testers
        )
        if not tested:
            found.append(task.key)
    return found


def bottlenecks(plan: ValidatedPlan) -> list[tuple[str, int]]:
    """Tasks more than :data:`BOTTLENECK_DEPENDENTS` others wait for directly, the widest first:
    when one of them is late or fails, that many tasks stand still."""
    dependents: dict[str, set[str]] = {}
    for edge in plan.edges:
        dependents.setdefault(edge.depends_on, set()).add(edge.task)
    order = {t.key: i for i, t in enumerate(plan.tasks)}
    wide = [(key, len(waiting)) for key, waiting in dependents.items()]
    wide = [w for w in wide if w[1] > BOTTLENECK_DEPENDENTS]
    return sorted(wide, key=lambda w: (-w[1], order.get(w[0], 0)))


def sprints_without_checkpoint(plan: ValidatedPlan) -> list[int]:
    """Sprints of the release (not the foundation, sprint 0) that end at no checkpoint with
    gates: every sprint has its own ``sprint-<n>`` checkpoint, and the last one ends at the
    run's ``final`` checkpoint (:mod:`aifp.orchestrator.sprints`)."""
    numbers = sorted({t.sprint for t in plan.tasks if t.sprint})
    checked = {c.name for c in plan.checkpoints if c.gates}
    return [
        n
        for n in numbers
        if f"sprint-{n}" not in checked and not (n == numbers[-1] and "final" in checked)
    ]


def review(plan: ValidatedPlan, *, required: Sequence[str] = ()) -> dict[str, Any]:
    """The deterministic review of a validated plan (see the module's docstring)."""
    untested_features = features_without_tests(plan, required)
    gateless = tasks_without_gates(plan)
    untested = untested_tasks(plan)
    chain = longest_chain(plan.tasks, list(plan.edges))
    wide = bottlenecks(plan)
    sprints = sprints_without_checkpoint(plan)
    return {
        "tasks": len(plan.tasks),
        "features_without_tests": untested_features[:MAX_LISTED],
        "tasks_without_gates": gateless[:MAX_LISTED],
        "untested_tasks": untested[:MAX_LISTED],
        "longest_chain": len(chain),
        "longest_chain_tasks": chain[:MAX_LISTED],
        "bottlenecks": [key for key, _ in wide[:MAX_LISTED]],
        "bottleneck_dependents": dict(wide[:MAX_LISTED]),
        "sprints_without_checkpoint": sprints[:MAX_LISTED],
        "totals": {
            "features_without_tests": len(untested_features),
            "tasks_without_gates": len(gateless),
            "untested_tasks": len(untested),
            "bottlenecks": len(wide),
            "sprints_without_checkpoint": len(sprints),
        },
    }
