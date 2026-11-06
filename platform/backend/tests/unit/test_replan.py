"""Re-plan diffs (04 Â§10.1): the R1-R6 rules against a run's current graph, pure."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.orchestrator.plan import PlanRejectedError
from aifp.orchestrator.replan import GraphTask, TriageReport, check
from aifp.orchestrator.states import TaskStatus

T = TaskStatus


def node(key: str, status: TaskStatus = T.PENDING, **overrides: Any) -> GraphTask:
    values: dict[str, Any] = {
        "key": key, "role": "backend_dev", "task_type": "implement_backend", "title": key,
        "goal": f"Build {key}.", "status": status, "depends_on": (), "after": (),
        "owned_paths": (f"app/{key}/**",), "gates": (), "priority": 50, "attempts": 0,
        "max_attempts": 3, "is_mandatory": True, "inserted_cause": "plan", "blocked_reason": None,
        "last_error": None, "complexity": None,
    }  # fmt: skip
    values.update(overrides)
    return GraphTask(**values)


def new(key: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "key": key, "role": "backend_dev", "task_type": "implement_backend", "title": key,
        "spec": f"Build {key}.", "requirements": [], "owned_paths": [f"app/{key}/**"],
        "depends_on": [], "gates": [], "priority": 50,
    }  # fmt: skip
    values.update(overrides)
    return values


def report(**diff: Any) -> TriageReport:
    return TriageReport.model_validate({"decision": "replan", "summary": "Fix it.", **diff})


def failed_chain() -> list[GraphTask]:
    """api failed after three attempts; client is blocked by it; docs is unrelated and done."""
    return [
        node("scaffold", T.COMPLETED),
        node("api", T.FAILED, depends_on=("scaffold",), attempts=3),
        node("client", T.BLOCKED, depends_on=("api",), blocked_reason="dependency_failed:api"),
        node("e2e", T.BLOCKED, depends_on=("client",), blocked_reason="dependency_blocked:client"),
        node("docs", T.RUNNING),
    ]


def test_changing_a_failed_task_reopens_it_and_what_it_blocked() -> None:
    checked = check(failed_chain(), report(modify=[{"key": "api", "spec": "Only /items."}]))
    assert checked.reopened == ("api",)
    assert checked.unblocked == ("client", "e2e")  # transitively
    assert (checked.cancelled, checked.retired) == ((), ())
    assert checked.critical_path["api"] == 2 + 2 + 2  # api, client and e2e (m = 2 each)


def test_an_empty_change_retries_a_failed_task_as_it_is() -> None:
    assert check(failed_chain(), report(modify=[{"key": "api"}])).reopened == ("api",)


def test_a_failed_task_can_be_replaced_by_new_tasks() -> None:
    checked = check(
        failed_chain(),
        report(
            remove=["api"],
            add=[new("api-core"), new("api-routes", depends_on=["api-core", "scaffold"])],
            modify=[{"key": "client", "depends_on": ["api-routes"]}],
        ),
    )
    assert (checked.retired, checked.reopened, checked.unblocked) == (
        ("api",), ("client",), ("e2e",),
    )  # fmt: skip
    hard = {(e.task, e.depends_on) for e in checked.edges if e.kind == "hard"}
    assert {("client", "api-routes"), ("api-routes", "api-core")} <= hard
    assert ("client", "api") not in hard


def test_removing_an_open_task_cancels_it() -> None:
    graph = [*failed_chain(), node("extra", T.READY)]
    checked = check(graph, report(modify=[{"key": "api"}], remove=["extra"]))
    assert checked.cancelled == ("extra",)


@pytest.mark.parametrize(
    ("diff", "message"),
    [
        ({}, "R1 a replan needs at least one"),
        ({"modify": [{"key": "api"}], "add": [new("docs")]}, "R2 docs: a task with this key"),
        (
            {"modify": [{"key": "api"}], "add": [new("tt", role="testing")]},
            "R2 tt: role testing cannot do implement_backend",
        ),
        (
            {"modify": [{"key": "api"}, {"key": "scaffold", "spec": "x"}]},
            "R3 scaffold: it is completed",
        ),
        ({"modify": [{"key": "api"}, {"key": "docs", "spec": "x"}]}, "R3 docs: it is running"),
        ({"modify": [{"key": "nope", "spec": "x"}]}, "R3 nope: there is no such task"),
        (
            {"modify": [{"key": "api"}], "remove": ["api"]},
            "R3 api: a task can be changed or removed once",
        ),
        ({"remove": ["api"]}, "R6 client stays blocked"),
        (
            {"remove": ["api", "client"], "modify": [{"key": "e2e", "depends_on": ["client"]}]},
            "R4 e2e: depends on client, which is removed by this re-plan",
        ),
        (
            {"modify": [{"key": "client", "spec": "x"}]},
            "R4 client: depends on api, which is failed",
        ),
        (
            {"modify": [{"key": "api", "depends_on": ["e2e"]}]},
            "R5 the dependency graph would have a cycle",
        ),
    ],
)
def test_rejections_explain_the_rule(diff: dict[str, Any], message: str) -> None:
    with pytest.raises(PlanRejectedError) as caught:
        check(failed_chain(), report(**diff))
    assert any(p.startswith(message) for p in caught.value.problems), caught.value.problems


def test_attempts_have_a_ceiling_and_debugging_tasks_are_not_triaged() -> None:
    graph = [
        node("api", T.FAILED, attempts=10, max_attempts=10),
        node("debug-final-1", T.FAILED, inserted_cause="debug", role="debugging"),
    ]
    with pytest.raises(PlanRejectedError) as caught:
        check(graph, report(modify=[{"key": "api"}, {"key": "debug-final-1"}]))
    assert caught.value.problems == [
        "R3 debug-final-1: debugging tasks belong to their checkpoint",
        "R3 api: it used all 10 attempts; remove it, add a new task",
    ]
    assert check(graph, report(remove=["api"])).retired == ("api",)  # no R6 for debug tasks


def test_an_empty_change_of_an_open_task_is_rejected() -> None:
    with pytest.raises(PlanRejectedError, match="R3 extra: the change is empty"):
        check([node("extra")], report(modify=[{"key": "extra"}]))


def test_the_diff_document_lists_only_changed_fields() -> None:
    answer = report(
        add=[new("xx")], modify=[{"key": "api", "priority": 90}], remove=["y"],
        diagnosis=[{"task": "api", "cause": "Too broad."}, {"task": "api", "cause": "No tests."}],
    )  # fmt: skip
    assert answer.diff()["modify"] == [{"key": "api", "priority": 90}]
    assert answer.diff()["remove"] == ["y"]
    assert answer.note_for("api") == "Too broad.\nNo tests."
    assert answer.note_for("xx") is None
