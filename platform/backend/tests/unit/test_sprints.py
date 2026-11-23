"""Sprints of a phase, without a model: the release's features in the order a team builds them,
grouped by story points (aifp.requirements.sprints), and the release's plan built sprint by
sprint (aifp.orchestrator.sprints)."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from aifp.agents.planner import brief, release_size, with_final_gates
from aifp.orchestrator.plan import Checkpoint, validate
from aifp.orchestrator.sprints import FOUNDATION, SPRINT_GATES, task_sprints, with_sprints
from aifp.requirements.features import Feature, release_brief
from aifp.requirements.phases import module_rank
from aifp.requirements.sprints import (
    Planned,
    assign,
    capacity_for,
    order,
    points,
)

MODULES = [
    {"key": "orders", "name": "Orders"},
    {"key": "reports", "name": "Reports"},
    {"key": "catalog", "name": "Catalog"},
    {"key": "accounts", "name": "Accounts and sign-in"},
]


def feature(module: str, priority: str, size: str = "M", position: int = 0) -> Planned:
    return Planned(uuid4(), module, priority, size, position)


def test_the_foundation_comes_first_then_priority_then_the_modules_that_read_across() -> None:
    assert [module_rank(m["key"], m["name"]) for m in MODULES] == [1, 2, 1, 0]
    login = feature("accounts", "should", position=9)
    report = feature("reports", "must", position=1)
    order_must = feature("orders", "must", position=5)
    catalog_must = feature("catalog", "must", position=2)
    order_could = feature("orders", "could", position=3)
    catalog_should = feature("catalog", "should", position=4)
    ordered = order([order_could, report, catalog_should, catalog_must, order_must, login], MODULES)
    assert ordered == [
        login,  # accounts first, whatever its priority
        order_must,  # must: the core modules in the analyst's order...
        catalog_must,
        report,  # ...then the module that reads across them
        catalog_should,
        order_could,
    ]


def test_sprints_fill_up_to_the_capacity_in_order_and_a_big_story_sits_alone() -> None:
    a, b, c, d, e = (feature("orders", "must", size) for size in ("M", "M", "S", "L", "M"))
    big = Planned(uuid4(), "orders", "must", "L", 9)
    sprint = assign([a, b, c, d, e, big], capacity=5)
    # 2 + 2 + 1 = 5 | 4 (+2 would be 6) | 2 | then L = 4 does not fit after 2.
    assert [sprint[f.id] for f in (a, b, c, d, e, big)] == [1, 1, 1, 2, 3, 4]
    huge = assign([Planned(uuid4(), "orders", "must", "L", 0)], capacity=2)
    assert list(huge.values()) == [1]  # larger than a sprint: one of its own
    assert points("S") + points("M") + points("L") + points("?") == 1 + 2 + 4 + 2


def test_a_story_a_person_moved_stays_and_the_others_plan_around_it() -> None:
    a = feature("orders", "must")
    pinned = Planned(uuid4(), "orders", "could", "M", 9, pinned=1)
    b = feature("orders", "must")
    c = feature("orders", "must")
    sprint = assign([a, b, c, pinned], capacity=4)
    # Sprint 1 holds the pinned story (2) and a (2); b and c go on to sprint 2.
    assert (sprint[pinned.id], sprint[a.id], sprint[b.id], sprint[c.id]) == (1, 1, 2, 2)


def task(
    key: str,
    requirements: list[str],
    depends_on: list[str] | None = None,
    task_type: str = "implement_backend",
) -> dict[str, Any]:
    role = {
        "implement_backend": "backend_dev",
        "implement_frontend": "frontend_dev",
        "design_architecture": "architect",
        "implement_db_migration": "database",
    }[task_type]
    return {
        "key": key, "role": role, "task_type": task_type, "title": key, "spec": f"Build {key}.",
        "requirements": requirements, "owned_paths": [f"app/modules/{key}/**"],
        "depends_on": depends_on or [], "gates": [], "priority": 50,
    }  # fmt: skip


def plan() -> Any:
    return validate(
        {
            "schema_version": 1,
            "tasks": [
                task("design", [], task_type="design_architecture") | {"owned_paths": ["docs/**"]},
                task("signin", ["REQ-0001"], ["design"]),
                task("orders", ["REQ-0002"], ["signin"]),
                task("orders-ui", ["REQ-0002"], ["orders"], "implement_frontend")
                | {"owned_paths": ["frontend/src/features/orders/**"]},
                task("reports", ["REQ-0003"], ["design"]),
                task("migration-1", [], ["signin", "orders"], "implement_db_migration")
                | {"owned_paths": ["migrations/**"]},
            ],
            "checkpoints": [],
        }
    )


SPRINT_OF = {"REQ-0001": 1, "REQ-0002": 1, "REQ-0003": 2}


def test_each_task_is_in_its_features_sprint_and_never_before_what_it_waits_for() -> None:
    sprint = task_sprints(plan(), SPRINT_OF)
    assert sprint == {
        "design": FOUNDATION,  # no feature, nothing before it: the foundation
        "signin": 1,
        "orders": 1,
        "orders-ui": 1,
        "reports": 2,
        "migration-1": 1,  # no feature of its own: the sprint of what it waits for
    }


def test_a_sprint_is_no_barrier_and_each_but_the_last_ends_at_a_checkpoint() -> None:
    """A real build ran two of four agents: every first task of a sprint waited for every last
    task of the one before. A task of a later sprint waits only for its own dependencies (and the
    plan's edges between tasks whose owned paths overlap)."""
    raw = plan()
    planned = with_sprints(raw, SPRINT_OF)
    assert {t.key: t.sprint for t in planned.tasks}["reports"] == 2
    assert planned.edges == raw.edges  # no edge between sprints
    reports = next(t for t in planned.tasks if t.key == "reports")
    assert reports.depends_on == ("design",)  # it may start alongside sprint 1
    [sprint_one] = [c for c in planned.checkpoints if c.name == "sprint-1"]
    assert set(sprint_one.after) == {"signin", "orders", "orders-ui", "migration-1"}
    assert sprint_one.gates == SPRINT_GATES
    assert not [c for c in planned.checkpoints if c.name == "sprint-2"]  # the final one's
    assert planned.snapshot()["tasks"][1]["sprint"] == 1
    assert with_sprints(plan(), {}).tasks[1].sprint is None  # not a release in sprints


FEATURES = [
    Feature("REQ-0001", "Sign in", "", "must", "accounts", "S", (("AC-0001.1", "It works"),)),
    Feature("REQ-0003", "Monthly report", "", "should", "reports", "M", ()),
]


def test_the_planner_reads_the_release_by_sprint_with_a_migration_per_sprint() -> None:
    text = release_brief(1, FEATURES, {"REQ-0001": 1, "REQ-0003": 2})
    assert text.splitlines()[1:] == [
        "Sprint 1:",
        "- [accounts] REQ-0001 Sign in (must, S): It works",
        "Sprint 2:",
        "- [reports] REQ-0003 Monthly report (should, M)",
    ]
    # One sprint only: by module, as before.
    assert "Sprint" not in release_brief(1, FEATURES, {"REQ-0001": 1, "REQ-0003": 1})
    assert "per sprint" in release_size(2)
    assert "per sprint" not in release_size(1)
    planned = brief(
        {"name": "Shop", "mode": "build"},
        {"prompt": "Build release 1.", "release": 1},
        [],
        release_features=FEATURES,
        sprints={"REQ-0001": 1, "REQ-0003": 2},
    )
    assert "The release is built in sprints" in planned
    assert "Sprint 2:" in planned


def test_a_release_ends_with_its_stories_in_a_browser_and_the_kit_writes_their_tests() -> None:
    screens = validate(
        {
            "schema_version": 1,
            "tasks": [
                task("orders-ui", ["REQ-0002"], task_type="implement_frontend")
                | {"owned_paths": ["frontend/src/features/orders/**"]},
            ],
            "checkpoints": [],
        }
    )
    release = SimpleNamespace(kind="build", params={"release": 1})
    [final] = [c for c in with_final_gates(screens, release).checkpoints if c.name == "final"]  # type: ignore[arg-type]
    assert "e2e_tests" in final.gates
    # The same served app is audited in a browser (aifp.gates.webaudit), never blocking there.
    assert {"accessibility", "performance"} <= set(final.gates)
    plain = SimpleNamespace(kind="build", params={"prompt": "A shop."})
    [final] = [c for c in with_final_gates(screens, plain).checkpoints if c.name == "final"]  # type: ignore[arg-type]
    assert "e2e_tests" not in final.gates  # a build that is not a release of a scope
    assert not {"accessibility", "performance"} & set(final.gates)

    asked = brief(
        {"name": "Shop", "mode": "build"},
        {"prompt": "Build release 1.", "release": 1},
        [],
        release_features=FEATURES,
        sprints={"REQ-0001": 1, "REQ-0003": 2},
        e2e=True,
    )
    assert "in each sprint, after its screens, one task (role" in asked
    assert "`e2e/test_<key>.py`" in asked
    other = brief(
        {"name": "Shop", "mode": "build"},
        {"prompt": "Build release 1.", "release": 1},
        [],
        release_features=FEATURES,
    )
    assert "e2e/README.md" not in other  # built without the kit's tests: none to write


def test_a_sprint_is_sized_to_the_phase_unless_a_person_chose() -> None:
    """Every sprint ends at a checkpoint that builds and checks the application: a phase is a
    handful of sprints, not one per two stories."""
    assert capacity_for(97, None) == 17  # about six sprints
    assert capacity_for(9, None) == 8  # never smaller than eight points
    assert capacity_for(1000, None) == 40  # never larger than the cap
    assert capacity_for(97, 5) == 5  # a person's choice stands


def test_a_sprint_checkpoint_the_planner_named_gets_the_sprint_gates() -> None:
    """Told about the sprints, the planner names a checkpoint after one, without gates: it would
    validate nothing (a real build's sprints went unchecked until the final checkpoint)."""
    raw = plan()
    named = dataclasses.replace(
        raw,
        checkpoints=(*raw.checkpoints, Checkpoint(name="sprint-1", after=("orders",))),
    )
    [sprint_one] = [c for c in with_sprints(named, SPRINT_OF).checkpoints if c.name == "sprint-1"]
    assert sprint_one.gates == SPRINT_GATES
    assert set(sprint_one.after) == {"orders", "signin", "orders-ui", "migration-1"}
