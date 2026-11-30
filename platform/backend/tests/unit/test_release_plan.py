"""A release of an approved scope is planned story by story: the planner reads every feature of
the release by module, the plan gives each one an implementation task (V3), and each task's
agent reads its features in full, acceptance criteria included."""

from __future__ import annotations

from itertools import pairwise
from typing import Any

import pytest

from aifp.agents.planner import brief
from aifp.orchestrator.plan import PlanRejectedError, validate
from aifp.requirements.features import (
    MAX_TASK_FEATURES,
    Feature,
    _features,
    release_brief,
    task_brief,
)

PROJECT = {"name": "Academy", "mode": "build"}
COURSES = Feature(
    key="REQ-0001",
    title="Create a course",
    description="As an instructor, I want to create a course so that students can enrol.",
    priority="must",
    module="courses",
    size="M",
    criteria=(("AC-0001.1", "It is listed"), ("AC-0001.2", "It has a slug")),
)
GRADES = Feature(
    key="REQ-0002",
    title="Grade an assignment",
    description="As an instructor, I want to grade submissions.",
    priority="should",
    module="assessments",
    size="L",
    criteria=(("AC-0002.1", "The student sees the grade"),),
)


class _Row:
    def __init__(self, **values: Any) -> None:
        self._mapping = {"size": None, "module_key": None, "priority": "should", **values}


def task(key: str, requirements: list[str], task_type: str = "implement_backend") -> dict[str, Any]:
    role = {"implement_backend": "backend_dev", "implement_frontend": "frontend_dev"}.get(
        task_type, "code_review"
    )
    return {
        "key": key, "role": role, "task_type": task_type, "title": key, "spec": f"Build {key}.",
        "requirements": requirements, "owned_paths": [f"app/modules/{key}/**"],
        "depends_on": [], "gates": ["compile"], "priority": 50,
    }  # fmt: skip


def graph(*tasks: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": 1, "tasks": list(tasks), "checkpoints": []}


def test_v3_rejects_a_plan_that_leaves_a_feature_without_an_implementation_task() -> None:
    plan = graph(
        task("courses", ["REQ-0001"]),
        # A review repeats the keys of what it reviews: it does not build the feature.
        task("review", ["REQ-0002"], task_type="review_code") | {"owned_paths": []},
    )
    with pytest.raises(PlanRejectedError) as rejected:
        validate(plan, required=["REQ-0001", "REQ-0002"])
    [problem] = rejected.value.problems
    assert problem.startswith("V3 1 features of the release have no implementation task")
    assert "REQ-0002" in problem
    assert "REQ-0001" not in problem

    covered = graph(
        task("courses", ["REQ-0001"]),
        task("grades-ui", ["REQ-0002"], task_type="implement_frontend")
        | {"owned_paths": ["frontend/src/features/assessments/**"]},
    )
    assert len(validate(covered, required=["REQ-0001", "REQ-0002"]).tasks) == 2
    assert validate(graph(task("shop", []))).tasks  # no release: no coverage rule


def test_v3_lists_at_most_forty_missing_keys() -> None:
    required = [f"REQ-{n:04d}" for n in range(1, 51)]
    with pytest.raises(PlanRejectedError) as rejected:
        validate(graph(task("shop", [])), required=required)
    assert "REQ-0040" in rejected.value.problems[0]
    assert "REQ-0041" not in rejected.value.problems[0]
    assert "and 10 more" in rejected.value.problems[0]


def test_a_task_brief_carries_each_feature_with_its_acceptance_criteria() -> None:
    text = task_brief([COURSES, GRADES])
    assert "- REQ-0001 Create a course (priority must, module courses)" in text
    assert "  As an instructor, I want to create a course" in text
    assert "  - AC-0001.2 It has a slug" in text
    assert "  - AC-0002.1 The student sees the grade" in text
    assert "acceptance criteria are the definition of done" in text
    assert '@pytest.mark.req("REQ-0012")' in text  # how coverage counts a test
    many = [COURSES] * (MAX_TASK_FEATURES + 2)
    assert task_brief(many).count("- REQ-0001 Create a course") == MAX_TASK_FEATURES


def test_features_follow_the_task_keys_and_keep_a_criterion_named_alone() -> None:
    rows = [
        _Row(req_key="REQ-0001", kind="functional", title="Create a course", description="",
             parent=None, module_key="courses"),
        _Row(req_key="AC-0001.1", kind="acceptance_criterion", title="It is listed",
             description="", parent="REQ-0001"),
        _Row(req_key="REQ-0002", kind="functional", title="Grade", description="", parent=None),
        _Row(req_key="AC-0003.1", kind="acceptance_criterion", title="Exports a CSV",
             description="", parent="REQ-0003"),
    ]  # fmt: skip
    found = _features(rows, ["REQ-0002", "REQ-0001", "AC-0003.1"])
    assert [f.key for f in found] == ["REQ-0002", "REQ-0001", "REQ-0003"]
    assert found[1].criteria == (("AC-0001.1", "It is listed"),)
    assert (found[2].title, found[2].criteria) == ("", (("AC-0003.1", "Exports a CSV"),))
    assert "- AC-0003.1 Exports a CSV" in task_brief(found)


def test_the_release_brief_groups_the_features_by_module() -> None:
    text = release_brief(1, [GRADES, COURSES])
    assert text.startswith("Features of release 1 by module")
    grades = "- REQ-0002 Grade an assignment (should, L): The student sees the grade"
    assert f"assessments:\n{grades}" in text
    assert "courses:\n- REQ-0001 Create a course (must, M): It is listed; It has a slug" in text


def test_the_planner_brief_of_a_release_plans_story_by_story() -> None:
    params = {
        "release": 1,
        "prompt": "Build release 1 of the approved product scope (LMS).\n\n"
        "Features of release 1:\n- REQ-0001 [courses] Create a course (must)",
    }
    text = brief(PROJECT, params, [], release_features=[COURSES, GRADES])
    assert "Build release 1 of the approved product scope (LMS)." in text
    assert "- REQ-0001 [courses]" not in text  # the short list is replaced by the full one
    assert "courses:\n- REQ-0001 Create a course (must, M)" in text
    assert "story by story" in text
    assert "rejected otherwise (V3)" in text
    assert "3 to 20 tasks" not in text
    assert "plan no separate frontend test tasks" in text

    plain = brief(PROJECT, {"prompt": "Build a shop."}, [])
    assert "3 to 20 tasks" in plain
    assert "story by story" not in plain
    assert "one test task per two or three screens" in plain


def test_the_planner_brief_asks_for_short_chains_and_one_migration_owner() -> None:
    text = brief(PROJECT, {"release": 1}, [], release_features=[COURSES, GRADES])
    assert "Fan out, never chain a module" in text
    assert "`app/modules/<module>_<part>/**`" in text
    assert "the longest chain about 10 tasks" in text
    assert "It alone owns `migrations/versions/**`" in text
    assert "Tasks of one module follow each other" not in text


def chained(count: int) -> dict[str, Any]:
    tasks = [task(f"t{n:02d}", ["REQ-0001"]) for n in range(count)]
    for before, after in pairwise(tasks):
        after["depends_on"] = [before["key"]]
    return graph(*tasks)


def test_v15_notes_a_long_chain_of_dependent_tasks_without_rejecting_the_plan() -> None:
    plan = validate(chained(14))
    [note] = [n for n in plan.notes if n.startswith("V15")]
    assert "is 14 tasks (t00 -> t01 -> t02 -> t03 -> ... -> t11 -> t12 -> t13)" in note

    assert not [n for n in validate(chained(12)).notes if n.startswith("V15")]
    wide = graph(*(task(f"w{n:02d}", ["REQ-0001"]) for n in range(30)))
    assert not [n for n in validate(wide).notes if n.startswith("V15")]


SCREENS = [("39:439", "V3 · Dashboard"), ("40:457", "V3 · Step 1 · Source")]


def test_v15_rejects_a_plan_that_leaves_a_figma_screen_without_a_frontend_task() -> None:
    dashboard = task("dashboard-ui", ["REQ-0001"], task_type="implement_frontend") | {
        "owned_paths": ["frontend/src/features/dashboard/**"],
        "spec": "Build the Dashboard as frame 39-439 shows it.",
    }
    # A backend task naming the node does not build the screen, and 139:4390 is not 39:439.
    api = task("source-api", ["REQ-0001"]) | {"spec": "Data for screen 40:457 and 139:4390."}
    with pytest.raises(PlanRejectedError) as rejected:
        validate(graph(dashboard, api), screens=SCREENS)
    [problem] = rejected.value.problems
    assert problem.startswith("V15 1 screens of the Figma prototype have no frontend task")
    assert "V3 · Step 1 · Source (40:457)" in problem
    assert "Dashboard" not in problem
    source = task("source-ui", ["REQ-0001"], task_type="implement_frontend") | {
        "owned_paths": ["frontend/src/features/source/**"],
        "title": "Step 1 Source (40:457)",
    }
    assert len(validate(graph(dashboard, api, source), screens=SCREENS).tasks) == 3


def test_the_brief_plans_the_frontend_by_the_prototypes_screens() -> None:
    project = {"name": "Flix", "mode": "new", "description": "", "tech_stack": {}}
    screens = [
        {
            "node_id": "39:439",
            "name": "V3 · Dashboard",
            "links": ["Evaluate a product -> 40:457", "Reports -> 154:2538"],
            "text": "Dashboard · How ready your products are",
        }
    ]
    text = brief(project, {"prompt": "Build it"}, [], screens=screens)
    assert "The project's Figma prototype IS the application" in text
    assert "One `app-shell` task" in text
    assert "- 39:439 V3 · Dashboard" in text
    assert "links: Evaluate a product -> 40:457; Reports -> 154:2538" in text
    assert "IS the application" not in brief(project, {"prompt": "Build it"}, [])
