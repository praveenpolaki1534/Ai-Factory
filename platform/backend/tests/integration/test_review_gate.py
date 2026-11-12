"""The ``code_review`` gate end to end (04 §11.5, 08 §B2): a reviewer's blocking finding fails
the gate and goes to the file's owner as a fix; after the fix the reviewer looks again and the
gate passes. Scripted agents; no real model is called."""

from __future__ import annotations

from typing import Any

from aifp.agents.runtime import Outcome
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_followups import ROUTES, patch, report
from tests.integration.test_run_views import base, owner

REVIEW = task(
    "review",
    role="code_review",
    task_type="review_code",
    owned_paths=[],
    read_paths=["app/**"],
    depends_on=["api"],
)
BLOCKING = {
    "id": "rev-1",
    "severity": "error",
    "confidence": "high",
    "category": "correctness",
    "file": "app/api/routes.py",
    "line": 1,
    "summary": "ROUTES is empty, so no route is ever served",
    "suggested_fix": "Add 'jobs' to ROUTES.",
}
NOTE = {
    "id": "rev-2",
    "severity": "warning",
    "confidence": "medium",
    "category": "maintainability",
    "file": "app/api/routes.py",
    "summary": "ROUTES has no type annotation",
}


def review(summary: str, findings: list[dict[str, Any]] | None) -> list[Any]:
    payload = {} if findings is None else {"findings": findings}
    return [
        (
            "task.report",
            {
                "status": "completed",
                "summary": summary,
                "changed_files": [],
                "role_payload": payload,
            },
        )
    ]


async def review_gates(w: World) -> list[tuple[Any, ...]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT attempt, status, blocking, scope, cardinality(evidence_exec_ids), "
        "jsonb_array_length(result->'blockers') FROM quality_gate_results "
        "WHERE gate_type = 'code_review' ORDER BY created_at",
    )
    return [tuple(r) for r in rows]


async def test_a_blocking_finding_is_fixed_and_reviewed_again(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api/**"]), REVIEW)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()  # api merged; the review is dispatched

    w.provider.turns = [review("One defect.", [BLOCKING, NOTE])]
    assert await w.execute("review") is Outcome.CHANGE_REQUEST
    assert await review_gates(w) == [(1, "fail", True, "task", 0, 1)]
    reviewer = await w.task("review")
    assert (reviewer.status, reviewer.wait_reason) == ("waiting", "change_request")
    follow = await w.task("cr-review-1")
    assert (follow.role, follow.owned_paths) == ("backend_dev", ["app/api/routes.py"])
    assert "ROUTES is empty" in follow.spec["goal"]
    assert "Suggested fix: Add 'jobs' to ROUTES." in follow.spec["goal"]
    assert "no type annotation" not in follow.spec["goal"]  # only what blocks is sent

    await w.tick()  # the fix is dispatched
    w.provider.turns = [
        [patch("app/api/routes.py", ROUTES, "ROUTES = []", "ROUTES = ['jobs']")],
        [report("Added the jobs route.", ["app/api/routes.py"])],
    ]
    assert await w.execute("cr-review-1") is Outcome.REPORTED
    await w.tick()  # the fix merged: the reviewer is dispatched again

    w.provider.turns = [review("Fixed; one note left.", [NOTE])]
    assert await w.execute("review") is Outcome.REPORTED
    assert await review_gates(w) == [
        (1, "fail", True, "task", 0, 1),
        (2, "warn", False, "task", 0, 0),
    ]
    assert (await w.task("review")).status == "completed"

    latest = (await owner(w).get(f"{base(w)}/gates")).json()["items"]
    [gate] = [g for g in latest if g["gate_type"] == "code_review"]
    assert (gate["status"], gate["attempt"], gate["blockers_count"]) == ("warn", 2, 0)
    detail = (await owner(w).get(f"{base(w)}/gates/{gate['id']}")).json()["result"]
    assert detail["metrics"]["warnings"] == 1
    assert detail["metrics"]["non_blocking"][0]["id"] == "rev-2"


async def test_a_review_without_findings_is_not_a_verdict(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api/**"]), REVIEW)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/routes.py", "content": ROUTES})],
        [report("Routes.", ["app/api/routes.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()

    w.provider.turns = [review("Looks fine.", None)]  # no `findings` at all
    assert await w.execute("review") is Outcome.FAILED
    assert await review_gates(w) == []
    reviewer = await w.task("review")
    assert reviewer.status != "completed"
    [execution] = await owner_sql(
        w.owner_url,
        "SELECT error_class FROM agent_executions WHERE task_id = :t",
        {"t": reviewer.id},
    )
    assert execution[0] == "output_invalid"
