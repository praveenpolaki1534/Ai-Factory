"""Planning a feature of an existing application (17 §5.1 step 5, §5.3; E6): layered sprints
with a checkpoint between them, held to the baseline's gates, their names on the plan approval,
and the design review of the screens against the application's own design."""

from __future__ import annotations

from typing import Any

from aifp.agents import modernize
from aifp.agents.planner import role_scopes, with_final_gates
from aifp.orchestrator import approvals
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import DESIGN_REVIEW_KEY, DESIGN_REVIEW_SPEC, validate
from aifp.orchestrator.sprints import feature_sprints, sprint_names, with_feature_sprints

BASELINE: dict[str, Any] = {
    "commit_sha": "a" * 40,
    "gates": {"compile": "pass", "backend_start": "pass", "regression_tests": "pass"},
    "tests": {"total": 4, "passed": 4, "failed": 0, "known": []},
}


def task(key: str, role: str, task_type: str, paths: list[str], deps: list[str],
         size: str = "s", **extra: Any) -> dict[str, Any]:  # fmt: skip
    return {"key": key, "role": role, "task_type": task_type, "title": key.title(),
            "spec": "Do it.", "owned_paths": paths, "depends_on": deps,
            "gates": ["compile", "unit_tests"] if role != "architect" else [], "priority": 50,
            "estimate": {"complexity": size}, **extra}  # fmt: skip


def graph(*, screens: bool = True, tests: bool = True) -> dict[str, Any]:
    tasks = [
        task("impact", "architect", "impact_analysis", ["docs/architecture/impact-x.md"], []),
        task("api", "backend_dev", "implement_backend", ["app/reviews.py"], ["impact"], "m",
             requirements=["REQ-0001"]),
        task("migration", "database", "implement_db_migration",
             ["migrations/versions/0009_reviews.py"], ["impact"]),
    ]  # fmt: skip
    if screens:
        tasks.append(
            task(
                "screen",
                "frontend_dev",
                "implement_frontend",
                ["src/pages/Reviews.tsx", "src/components/ReviewRow.tsx"],
                ["api"],
                requirements=["REQ-0001"],
            )
        )
    if tests:
        tasks.append(
            task(
                "tests",
                "testing",
                "generate_tests",
                ["tests/test_reviews.py"],
                ["api", *(["screen"] if screens else [])],
            )
        )
    return {"schema_version": 1, "tasks": tasks, "checkpoints": []}


def planned(raw: dict[str, Any], *, design_review: bool = True) -> Any:
    return validate(
        raw, reviews=True, feature=True, write_scopes=role_scopes(), design_review=design_review
    )


def test_a_feature_with_screens_gets_a_design_review_after_them() -> None:
    plan = planned(graph())
    review = next(t for t in plan.tasks if t.key == DESIGN_REVIEW_KEY)
    assert (review.role, review.task_type, review.owned_paths) == ("code_review", "review_code", ())
    assert review.depends_on == ("screen",)
    assert review.read_paths[:2] == (
        ".ai-factory/knowledge/DESIGN_SYSTEM.md",
        ".ai-factory/knowledge/FRONTEND_COMPONENTS.md",
    )
    assert "src/pages/Reviews.tsx" in review.read_paths
    assert review.requirements == ("REQ-0001",)
    assert review.spec == DESIGN_REVIEW_SPEC
    assert "a new component that duplicates one the catalog lists" in review.spec
    assert any(n.startswith("Design review added after 1 screen task") for n in plan.notes)
    # No screens, no design review; nor for a project that is not an existing application.
    assert all(t.key != DESIGN_REVIEW_KEY for t in planned(graph(screens=False)).tasks)
    assert all(t.key != DESIGN_REVIEW_KEY for t in planned(graph(), design_review=False).tasks)


def test_a_feature_is_built_in_layered_sprints() -> None:
    plan = with_feature_sprints(planned(graph()))
    sprint = {t.key: t.sprint for t in plan.tasks}
    assert sprint["impact"] == 0  # the foundation
    assert (sprint["api"], sprint["migration"]) == (1, 1)  # data and APIs
    assert sprint["screen"] == 2  # the screens on them
    assert sprint["tests"] == 3  # the tests of both
    # A review has no layer: it goes with what it reviews.
    assert sprint["review-api"] == 1
    assert sprint[DESIGN_REVIEW_KEY] == 2
    assert sprint_names(plan) == {1: "Data and APIs", 2: "Screens", 3: "Tests and review"}
    names = [c.name for c in plan.checkpoints]
    assert names == ["final", "sprint-1", "sprint-2"]  # the last sprint ends at the final one
    first = next(c for c in plan.checkpoints if c.name == "sprint-1")
    assert set(first.after) == {"api", "migration", "review-api"}
    assert plan.notes[-1] == (
        "Sprints: 1 Data and APIs; 2 Screens; 3 Tests and review, each but the last checked at "
        "its own checkpoint"
    )


def test_sprints_are_numbered_without_gaps_and_only_when_there_are_layers() -> None:
    backend = with_feature_sprints(planned(graph(screens=False)))
    assert {t.key: t.sprint for t in backend.tasks if t.key in {"api", "tests"}} == {
        "api": 1,
        "tests": 2,
    }
    assert sprint_names(backend) == {1: "Data and APIs", 2: "Tests and review"}
    single = planned(graph(screens=False, tests=False))
    assert feature_sprints(single) == {}
    assert with_feature_sprints(single) is single


def test_the_sprint_checkpoints_are_held_to_the_baseline() -> None:
    params = {"prompt": "x", "regression": {"suites": ["unit"], "baseline": True}, "extend": True}
    run = ExecutionRun(kind="feature", params=params, summary={"baseline": BASELINE})
    shaped = with_final_gates(with_feature_sprints(planned(graph())), run)
    gates = {c.name: c.gates for c in shaped.checkpoints}
    # What the untouched code passed, and test gates as the regression check.
    assert gates["sprint-1"] == ("compile", "regression_tests", "backend_start")
    assert gates["final"][-1] == "extend_rules"
    assert modernize.needs_baseline("feature", params)


def test_the_approval_names_the_sprints() -> None:
    plan = with_feature_sprints(planned(graph()))
    run = ExecutionRun(
        kind="feature",
        params={"prompt": "x", "regression": {"suites": ["unit"]}},
        plan=plan.snapshot(),
        plan_version=1,
        summary={},
    )
    details = approvals.plan_details(run)
    assert details["sprint_names"] == {
        "1": "Data and APIs",
        "2": "Screens",
        "3": "Tests and review",
    }
    assert {t["key"]: t.get("sprint") for t in details["tasks"]}["screen"] == 2
